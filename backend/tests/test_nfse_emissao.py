"""Emissão de NFS-e pela SEFIN Nacional: DPS no leiaute oficial, assinatura, envio, rejeição, falha de rede e cancelamento.
O transporte (POST/GET com TLS mútuo) é substituído por respostas no formato da API; nada sai da máquina."""
import base64
import gzip
import json

from lxml import etree
from signxml import XMLVerifier

from app.services import certificates as certs
from app.services import nfse_emissao as emi
from app.services.certificates import HttpResult
from tests.conftest import VALID_CNPJ
from tests.test_esocial import make_pfx, upload

NS = "http://www.sped.fazenda.gov.br/nfse"
CHAVE = ("3550308" + "2" + VALID_CNPJ + "2612" + "0" * 50)[:50]  # 50 dígitos de teste


def _ungz(b64):
    return gzip.decompress(base64.b64decode(b64))


def _gz(xml: bytes) -> str:
    return base64.b64encode(gzip.compress(xml)).decode()


def _nfse_xml(dps: bytes, chave: str = CHAVE) -> bytes:
    """NFS-e de teste no formato nacional, contendo a DPS enviada (como a SEFIN devolve)."""
    return (f'<NFSe xmlns="{NS}" versao="1.01"><infNFSe Id="NFS{chave}"><nNFSe>1</nNFSe><dhProc>2026-12-06T10:00:00-03:00</dhProc>'
            f'<emit><CNPJ>{VALID_CNPJ}</CNPJ><xNome>EMPRESA TESTE LTDA</xNome></emit>'
            f'<valores><vLiq>1500.00</vLiq><vISSQN>30.00</vISSQN></valores>').encode() + dps + b"</infNFSe></NFSe>"


def _setup(admin, company, **cfg):
    r = admin.put(f"/api/companies/{company}", json={"razao_social": "Empresa Teste Ltda", "cnpj": VALID_CNPJ,
                                                      "regime_tributario": "SIMPLES_NACIONAL", "cnae_principal": "6920601",
                                                      "codigo_municipio_ibge": "3550308", "inscricao_municipal": "1234567"})
    assert r.status_code == 200, r.text
    data, cert = make_pfx()
    c = upload(admin, data, company_id=company)
    body = {"environment": 2, "certificate_id": c["id"], "serie": "1", "proximo_numero": 1, "op_simp_nac": "3",
            "reg_ap_trib_sn": "1", "reg_esp_trib": "0", "c_trib_nac": "171901", "descricao": "Serviços de contabilidade", **cfg}
    r = admin.put(f"/api/companies/{company}/nfse/emit-config", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["pendencias"] == []
    return cert


EMISSAO = {"competencia": "2026-12-01", "valor": "1500.00", "descricao": "Honorários contábeis de novembro/2026",
           "tomador": {"documento": "11.222.333/0001-81", "nome": "Cliente Exemplo Ltda", "email": "fin@cliente.com.br",
                       "endereco": {"logradouro": "Av. Paulista", "numero": "1000", "bairro": "Bela Vista", "cep": "01310-100",
                                    "cod_municipio": "3550308"}}}


def test_dps_is_valid_signed_and_authorized(admin, company, monkeypatch):
    cert = _setup(admin, company)
    calls = []

    def fake_post(self, url, body, headers, ca_bundle, timeout=120):
        calls.append({"url": url, "body": body, "headers": headers})
        dps = _ungz(json.loads(body)["dpsXmlGZipB64"])
        return HttpResult(201, json.dumps({"tipoAmbiente": 2, "idDps": "x", "chaveAcesso": CHAVE,
                                           "nfseXmlGZipB64": _gz(_nfse_xml(dps)), "alertas": []}))

    monkeypatch.setattr(certs.PfxSigner, "post", fake_post)
    r = admin.post(f"/api/companies/{company}/nfse/emissions", json=EMISSAO)
    assert r.status_code == 201, r.text
    em = r.json()
    assert em["situacao"] == "AUTORIZADA" and em["chave"] == CHAVE and em["numero"] == 1 and em["nfse_id"]
    assert calls[0]["url"] == "https://sefin.producaorestrita.nfse.gov.br/SefinNacional/nfse"
    assert calls[0]["headers"]["Content-Type"] == "application/json"

    dps = _ungz(json.loads(calls[0]["body"])["dpsXmlGZipB64"])
    assert emi.validate(dps, signed=True) == []
    root = etree.fromstring(dps)
    inf = root.find(f"{{{NS}}}infDPS")
    assert inf.get("Id") == emi.dps_id("3550308", VALID_CNPJ, "1", 1) and len(inf.get("Id")) == 45
    assert inf.findtext(f"{{{NS}}}tpAmb") == "2" and inf.findtext(f".//{{{NS}}}vServ") == "1500.00"
    assert inf.findtext(f".//{{{NS}}}opSimpNac") == "3" and inf.findtext(f".//{{{NS}}}IM") == "1234567"
    assert inf.findtext(f".//{{{NS}}}toma/{{{NS}}}CNPJ") == "11222333000181"
    ref = root.find(".//{http://www.w3.org/2000/09/xmldsig#}Reference")
    assert ref.get("URI") == "#" + inf.get("Id")
    XMLVerifier().verify(dps, x509_cert=cert, id_attribute="Id")

    # A nota autorizada vai para as NFS-e da empresa (faturamento do Fator R)
    docs = admin.get(f"/api/companies/{company}/nfse/documents", params={"start": "2026-12-01", "end": "2026-12-31"}).json()
    nota = docs["notas"][0] if "notas" in docs else docs["documentos"][0]
    assert nota["direcao"] == "EMITIDA" and nota["origem"] == "EMISSAO"
    assert admin.get(f"/api/companies/{company}/nfse/emit-config").json()["proximo_numero"] == 2

    # Cancelamento: pedido de evento 101101 assinado, nota passa a cancelada
    def fake_cancel(self, url, body, headers, ca_bundle, timeout=120):
        calls.append({"url": url, "body": body})
        ped = _ungz(json.loads(body)["pedidoRegistroEventoXmlGZipB64"])
        evento = f'<evento xmlns="{NS}" versao="1.01"><infEvento Id="EVT{CHAVE}1011010"><nSeqEvento>1</nSeqEvento>'.encode() + ped + b"</infEvento></evento>"
        return HttpResult(201, json.dumps({"eventoXmlGZipB64": _gz(evento)}))

    monkeypatch.setattr(certs.PfxSigner, "post", fake_cancel)
    r = admin.post(f"/api/companies/{company}/nfse/emissions/{em['id']}/cancel", json={"motivo": "1", "justificativa": "curta"})
    assert r.status_code == 422
    r = admin.post(f"/api/companies/{company}/nfse/emissions/{em['id']}/cancel",
                   json={"motivo": "1", "justificativa": "Valor do serviço informado errado"})
    assert r.status_code == 200, r.text
    assert r.json()["situacao"] == "CANCELADA" and calls[-1]["url"].endswith(f"/nfse/{CHAVE}/eventos")
    ped = _ungz(json.loads(calls[-1]["body"])["pedidoRegistroEventoXmlGZipB64"])
    assert emi.validate(ped, "EVENTO", signed=True) == []
    XMLVerifier().verify(ped, x509_cert=cert, id_attribute="Id")
    docs = admin.get(f"/api/companies/{company}/nfse/documents", params={"start": "2026-12-01", "end": "2026-12-31"}).json()
    nota = (docs.get("notas") or docs.get("documentos"))[0]
    assert nota["situacao"] == "CANCELADA"


def test_rejection_and_network_failure(admin, company, monkeypatch):
    _setup(admin, company)
    state = {"n": 0}

    def fake_post(self, url, body, headers, ca_bundle, timeout=120):
        state["n"] += 1
        if state["n"] == 1:
            return HttpResult(400, json.dumps({"erros": [{"Codigo": "E0160", "Descricao": "Código de tributação nacional não "
                                                          "permitido para o município"}]}))
        if state["n"] == 2:
            raise ConnectionError("sem rede")
        dps = _ungz(json.loads(body)["dpsXmlGZipB64"])
        return HttpResult(201, json.dumps({"chaveAcesso": CHAVE, "nfseXmlGZipB64": _gz(_nfse_xml(dps))}))

    gets = []

    def fake_get(self, url, ca_bundle, timeout=120):
        gets.append(url)
        return HttpResult(404, json.dumps({"erros": [{"Codigo": "E404", "Descricao": "DPS não encontrada"}]}))

    monkeypatch.setattr(certs.PfxSigner, "post", fake_post)
    monkeypatch.setattr(certs.PfxSigner, "get", fake_get)
    base = f"/api/companies/{company}/nfse/emissions"
    rej = admin.post(base, json=EMISSAO).json()
    assert rej["situacao"] == "REJEITADA" and "[E0160]" in rej["mensagens"][0]
    err = admin.post(base, json=EMISSAO).json()
    assert err["situacao"] == "ERRO" and err["numero"] == 2 and "sem rede" in err["mensagens"][0]
    # Consultar: a SEFIN não tem a DPS -> reenvia a mesma DPS (mesmo número)
    assert admin.post(f"{base}/{rej['id']}/check").status_code == 422
    r = admin.post(f"{base}/{err['id']}/check")
    assert r.status_code == 200, r.text
    assert r.json()["situacao"] == "AUTORIZADA" and r.json()["numero"] == 2 and gets[0].endswith(f"/dps/{err['dps_id']}")


def test_emission_blocked_without_requirements(admin, company, client):
    r = admin.post(f"/api/companies/{company}/nfse/emissions", json=EMISSAO)
    assert r.status_code == 422 and "Emissão bloqueada" in r.json()["detail"]
    pend = admin.get(f"/api/companies/{company}/nfse/emit-config").json()["pendencias"]
    assert any("IBGE" in p for p in pend) and any("certificado" in p for p in pend)
    _setup(admin, company)
    r = admin.put(f"/api/companies/{company}/nfse/emit-config",
                  json={"environment": 1, "serie": "1", "proximo_numero": 1, "op_simp_nac": "3", "c_trib_nac": "171901"})
    assert r.status_code == 422 and "produção" in r.json()["detail"]
    from app.services.permissions import has_permission
    from app.models import Role
    assert has_permission(Role.CONTADOR, "fiscal.emitir") and not has_permission(Role.AUXILIAR, "fiscal.emitir")
