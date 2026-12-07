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
    if dps.startswith(b"<?xml"):
        dps = dps[dps.index(b"?>") + 2:]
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
    # a SEFIN recusa (E1229) XML sem a declaração de codificação UTF-8
    assert dps.startswith(b'<?xml version="1.0" encoding="UTF-8"?><DPS ')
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
        assert ped.startswith(b'<?xml version="1.0" encoding="UTF-8"?><pedRegEvento ')
        ped = ped[ped.index(b"?>") + 2:]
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


COMPLETA = {**EMISSAO, "valor": "10000.00", "informacoes_complementares": "Contrato 12/2026",
            "tomador": {**EMISSAO["tomador"], "inscricao_municipal": "998877", "telefone": "(16) 3333-4444"},
            "desconto_incondicionado": "100.00", "desconto_condicionado": "50.00", "aliquota": "2.00", "tp_ret_issqn": "2",
            "pis_cofins": {"cst": "01", "base": "9900.00", "aliq_pis": "0.65", "aliq_cofins": "3.00", "v_pis": "64.35",
                           "v_cofins": "297.00", "tp_ret": "3"},
            "ret_irrf": "148.50", "ret_csll": "99.00",
            "tributos_aproximados": {"tipo": "PERCENTUAL", "fed": "13.45", "est": "0", "mun": "2.00"},
            "ibscbs": {"c_ind_op": "100301", "ind_dest": "0", "ind_final": "0", "cst": "000", "c_class_trib": "000001"}}


def test_preview_full_form_valid_and_does_not_consume_number(admin, company):
    _setup(admin, company)
    r = admin.post(f"/api/companies/{company}/nfse/emissions/preview", json=COMPLETA)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["erros"] == [] and p["numero"] == 1 and p["serie"] == "1"
    root = etree.fromstring(p["xml"].encode())
    f = lambda tag: root.findtext(f".//{{{NS}}}{tag}")  # noqa: E731
    assert f("vDescIncond") == "100.00" and f("vDescCond") == "50.00" and f("tpRetISSQN") == "2" and f("pAliq") == "2.00"
    assert f("CST") == "01" and f("vPis") == "64.35" and f("tpRetPisCofins") == "3" and f("vRetIRRF") == "148.50"
    assert f("pTotTribFed") == "13.45" and f("xInfComp") == "Contrato 12/2026" and f("fone") == "1633334444"
    assert f("cIndOp") == "100301" and f("cClassTrib") == "000001" and f("finNFSe") == "0"
    t = p["totais"]
    # retenções: PIS 64,35 + COFINS 297 + IRRF 148,50 + CSLL 99 + ISS (10.000 - 100) x 2% = 198
    assert t["retencoes_federais"] == "608.85" and t["iss_retido_estimado"] == "198.00"
    assert t["liquido"] == "9043.15"
    cfg = admin.get(f"/api/companies/{company}/nfse/emit-config").json()
    assert cfg["proximo_numero"] == 1 and cfg["prestador"]["cnpj"] == VALID_CNPJ and cfg["ultima_nota"] is None


def test_preview_immunity_and_errors(admin, company):
    _setup(admin, company)
    url = f"/api/companies/{company}/nfse/emissions/preview"
    r = admin.post(url, json={**EMISSAO, "trib_issqn": "2"})
    assert r.status_code == 422 and "imunidade" in r.json()["detail"].lower()
    r = admin.post(url, json={**EMISSAO, "trib_issqn": "2", "tp_imunidade": "3", "aliquota": "2.00"})
    assert r.status_code == 200 and r.json()["erros"] == []
    root = etree.fromstring(r.json()["xml"].encode())
    assert root.findtext(f".//{{{NS}}}tpImunidade") == "3" and root.find(f".//{{{NS}}}pAliq") is None
    r = admin.post(url, json={**EMISSAO, "desconto_incondicionado": "2000.00"})
    assert r.status_code == 422 and "valor do serviço" in r.json()["detail"]
    r = admin.post(url, json={**EMISSAO, "ibscbs": {"c_ind_op": "100301"}})
    assert r.status_code == 422 and "IBS/CBS" in r.json()["detail"]
    r = admin.post(url, json={**EMISSAO, "tomador": None, "tp_ret_issqn": "2"})
    assert r.status_code == 422 and "tomador" in r.json()["detail"]


def test_load_previous_note_tomador_and_email(admin, company, monkeypatch):
    _setup(admin, company)

    def fake_post(self, url, body, headers, ca_bundle, timeout=120):
        dps = _ungz(json.loads(body)["dpsXmlGZipB64"])
        return HttpResult(201, json.dumps({"chaveAcesso": CHAVE, "nfseXmlGZipB64": _gz(_nfse_xml(dps))}))

    monkeypatch.setattr(certs.PfxSigner, "post", fake_post)
    em = admin.post(f"/api/companies/{company}/nfse/emissions", json=COMPLETA).json()
    assert em["situacao"] == "AUTORIZADA", em
    base = f"/api/companies/{company}"
    assert admin.get(f"{base}/nfse/emit-config").json()["ultima_nota"] == 1

    r = admin.get(f"{base}/nfse/emissions/load", params={"numero": "1"})
    assert r.status_code == 200, r.text
    n = r.json()
    assert n["origem"]["numero"] == "1" and n["valor"] == "10000.00" and n["desconto_incondicionado"] == "100.00"
    assert n["tomador"]["documento"] == "11222333000181" and n["tomador"]["inscricao_municipal"] == "998877"
    assert n["tomador"]["endereco"]["cep"] == "01310100" and n["tp_ret_issqn"] == "2"
    assert n["pis_cofins"]["tp_ret"] == "3" and n["ret_csll"] == "99.00"
    assert n["tributos_aproximados"] == {"tipo": "PERCENTUAL", "fed": "13.45", "est": "0.00", "mun": "2.00"}
    assert n["ibscbs"]["c_class_trib"] == "000001" and n["informacoes_complementares"] == "Contrato 12/2026"
    assert admin.get(f"{base}/nfse/emissions/load", params={"numero": "77"}).status_code == 404

    r = admin.get(f"{base}/nfse/tomador", params={"documento": "11.222.333/0001-81"})
    assert r.status_code == 200 and r.json()["nome"] == "Cliente Exemplo Ltda" and r.json()["fonte"] == "NFS-e nº 1"
    assert admin.get(f"{base}/nfse/tomador", params={"documento": "123"}).status_code == 422

    # e-mail: sem SMTP configurado, erro claro; com SMTP, envia com o XML anexo
    r = admin.post(f"{base}/nfse/emissions/{em['id']}/email", json={"para": ["fin@cliente.com.br"]})
    assert r.status_code == 422 and "SMTP" in r.json()["detail"]
    from app.services import mailer
    sent = []
    monkeypatch.setattr(mailer, "configured", lambda s: True)
    monkeypatch.setattr(mailer, "_connect", lambda s: _FakeSMTP(sent))
    monkeypatch.setattr(mailer.OfficeSettings, "smtp_from", "nfse@escritorio.com.br", raising=False)
    r = admin.post(f"{base}/nfse/emissions/{em['id']}/email", json={"para": ["fin@cliente.com.br"]})
    assert r.status_code == 200, r.text
    msg = sent[0]
    assert msg["To"] == "fin@cliente.com.br" and "NFS-e nº 1" in msg["Subject"]
    body = msg.get_body(("plain",)).get_content()
    assert "R$ 10.000,00" in body and CHAVE in body
    att = list(msg.iter_attachments())
    assert att[0].get_filename() == f"NFSe-{CHAVE}.xml" and b"<NFSe" in att[0].get_content()
    assert any("Enviada por e-mail" in m for m in r.json()["mensagens"])
    assert admin.post(f"{base}/nfse/emissions/{em['id']}/email", json={"para": ["x"]}).status_code == 422


class _FakeSMTP:
    def __init__(self, sent):
        self.sent = sent

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def send_message(self, msg):
        self.sent.append(msg)


def test_cep_lookup(admin, company, monkeypatch):
    import httpx

    class R:
        status_code = 200

        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    monkeypatch.setattr(httpx, "get", lambda url, timeout: R({"cep": "14010-100", "logradouro": "Rua Duque de Caxias",
                                                                 "bairro": "Centro", "localidade": "Ribeirão Preto", "uf": "SP",
                                                                 "ibge": "3543402"}) if "14010100" in url else R({"erro": "true"}))
    base = f"/api/companies/{company}/cep"
    r = admin.get(f"{base}/14010-100")
    assert r.status_code == 200 and r.json()["cod_municipio"] == "3543402" and r.json()["municipio"] == "Ribeirão Preto"
    assert admin.get(f"{base}/99999999").status_code == 404
    assert admin.get(f"{base}/123").status_code == 422

    def boom(url, timeout):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "get", boom)
    assert admin.get(f"{base}/14010100").status_code == 503


class _Resp:
    def __init__(self, status, data):
        self.status_code, self.data = status, data

    def json(self):
        return self.data


def test_tomador_autocomplete_and_receita(admin, company, monkeypatch):
    import httpx
    _setup(admin, company)
    base = f"/api/companies/{company}"
    r = admin.post(f"{base}/parties", json={"kind": "CLIENTE", "name": "Padaria Pão Bom Ltda", "document": "45.723.174/0001-10",
                                             "email": "contato@paobom.com.br"})
    assert r.status_code == 201, r.text
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        if "/cnpj/v1/45723174000110" in url:
            return _Resp(200, {"razao_social": "PADARIA PAO BOM LTDA", "descricao_tipo_de_logradouro": "RUA", "logradouro": "SAO SEBASTIAO",
                               "numero": "50", "complemento": "", "bairro": "CENTRO", "cep": "14015040", "municipio": "RIBEIRAO PRETO",
                               "uf": "SP", "ddd_telefone_1": "1639990000", "email": None})
        if "/cnpj/v1/06990590000123" in url:
            return _Resp(200, {"razao_social": "EMPRESA PUBLICA SA", "logradouro": "AV BRASIL", "numero": "1", "bairro": "JARDIM",
                               "cep": "01430001", "codigo_municipio_ibge": 3550308, "municipio": "SAO PAULO", "uf": "SP",
                               "descricao_situacao_cadastral": "ATIVA", "email": "NFE@EMPRESA.COM.BR"})
        if "viacep" in url and "14015040" in url:
            return _Resp(200, {"logradouro": "Rua São Sebastião", "bairro": "Centro", "localidade": "Ribeirão Preto", "uf": "SP", "ibge": "3543402"})
        return _Resp(404, {"message": "não encontrado"})

    monkeypatch.setattr(httpx, "get", fake_get)
    # lista para escolher: por nome e por começo do CNPJ
    assert [t["nome"] for t in admin.get(f"{base}/nfse/tomadores", params={"q": "pão"}).json()["tomadores"]] == ["Padaria Pão Bom Ltda"]
    assert admin.get(f"{base}/nfse/tomadores", params={"q": "45.723"}).json()["tomadores"][0]["documento"] == "45723174000110"
    assert admin.get(f"{base}/nfse/tomadores", params={"q": "zzz"}).json()["tomadores"] == []
    # cliente cadastrado: nome e e-mail do cadastro, endereço da Receita (IBGE pelo CEP)
    t = admin.get(f"{base}/nfse/tomador", params={"documento": "45723174000110"}).json()
    assert t["nome"] == "Padaria Pão Bom Ltda" and t["email"] == "contato@paobom.com.br" and t["telefone"] == "1639990000"
    assert t["endereco"]["logradouro"] == "RUA SAO SEBASTIAO" and t["endereco"]["cod_municipio"] == "3543402"
    # CNPJ que não está no sistema: vem da Receita
    t = admin.get(f"{base}/nfse/tomador", params={"documento": "06.990.590/0001-23"}).json()
    assert t["nome"] == "EMPRESA PUBLICA SA" and t["fonte"].startswith("Receita") and t["email"] == "nfe@empresa.com.br"
    assert t["endereco"]["cod_municipio"] == "3550308" and t["endereco"]["cep"] == "01430001"
    assert admin.get(f"{base}/nfse/tomador", params={"documento": "11222333000181"}).status_code == 404
    # CPF não tem consulta pública
    r = admin.get(f"{base}/nfse/tomador", params={"documento": "529.982.247-25"})
    assert r.status_code == 404 and "CPF" in r.json()["detail"]

    def offline(url, timeout):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "get", offline)
    assert admin.get(f"{base}/nfse/tomador", params={"documento": "06990590000123"}).status_code == 503
    # sem internet o cliente cadastrado continua vindo, só sem endereço
    t = admin.get(f"{base}/nfse/tomador", params={"documento": "45723174000110"}).json()
    assert t["nome"] == "Padaria Pão Bom Ltda" and t["endereco"] is None


def test_services_used_in_config(admin, company, monkeypatch):
    _setup(admin, company)

    def fake_post(self, url, body, headers, ca_bundle, timeout=120):
        dps = _ungz(json.loads(body)["dpsXmlGZipB64"])
        return HttpResult(201, json.dumps({"chaveAcesso": CHAVE, "nfseXmlGZipB64": _gz(_nfse_xml(dps))}))

    monkeypatch.setattr(certs.PfxSigner, "post", fake_post)
    assert admin.post(f"/api/companies/{company}/nfse/emissions", json={**EMISSAO, "c_trib_mun": "001"}).status_code == 201
    cfg = admin.get(f"/api/companies/{company}/nfse/emit-config").json()
    assert cfg["servicos_usados"] == [{"c_trib_nac": "171901", "c_trib_mun": "001", "c_nbs": None,
                                       "descricao": "Honorários contábeis de novembro/2026", "aliquota": None, "notas": 1}]


def test_xml_declaration_replaces_bom_and_old_declaration():
    d = b'<?xml version="1.0" encoding="UTF-8"?>'
    assert emi.with_declaration(b"<DPS/>") == d + b"<DPS/>"
    assert emi.with_declaration(b"\xef\xbb\xbf<?xml version='1.0' encoding='utf-8'?>\n<DPS/>") == d + b"<DPS/>"


def test_layout_by_environment_and_date():
    import datetime as dt
    from types import SimpleNamespace

    brt = dt.timezone(dt.timedelta(hours=-3))
    assert emi.layout_for(1, dt.datetime(2026, 12, 6, 23, 59, tzinfo=brt)) == "20260209"
    assert emi.layout_for(1, dt.datetime(2026, 12, 7, 0, 0, tzinfo=brt)) == "20261124"
    assert emi.layout_for(2, dt.datetime(2026, 12, 1, tzinfo=brt)) == "20261124"
    company = SimpleNamespace(codigo_municipio_ibge="3543402", cnpj=VALID_CNPJ, inscricao_municipal="1234567")
    cfg = SimpleNamespace(versao="1.01", serie="1", environment=1, op_simp_nac="3", reg_ap_trib_sn="1", reg_esp_trib="0",
                          data={"p_tot_trib_sn": "6.00"})
    d = {**COMPLETA, "competencia": dt.date(2026, 12, 6), "c_trib_nac": "040101", "c_nbs": "123012200", "local_prestacao": "3543402",
         "tomador": {**COMPLETA["tomador"], "documento": "11222333000181",
                     "endereco": {**COMPLETA["tomador"]["endereco"], "cep": "01310100"}}}
    now = dt.datetime(2026, 12, 6, 20, 0, tzinfo=brt)
    for layout in ("20260209", "20261124"):
        _, xml = emi.build_dps(company, cfg, 9, d, now, layout)
        assert emi.dps_layout(xml) == layout and emi.validate(xml) == [], (layout, emi.validate(xml))
        inf = etree.fromstring(xml).find(f"{{{NS}}}infDPS")
        assert (inf.find(f"{{{NS}}}finNFSe") is not None) == (layout == "20261124")
        assert (inf.find(f"{{{NS}}}IBSCBS/{{{NS}}}finNFSe") is not None) == (layout == "20260209")


def test_danfse_pdf_download(admin, company, monkeypatch):
    _setup(admin, company)

    def fake_post(self, url, body, headers, ca_bundle, timeout=120):
        dps = _ungz(json.loads(body)["dpsXmlGZipB64"])
        return HttpResult(201, json.dumps({"chaveAcesso": CHAVE, "nfseXmlGZipB64": _gz(_nfse_xml(dps))}))

    monkeypatch.setattr(certs.PfxSigner, "post", fake_post)
    em = admin.post(f"/api/companies/{company}/nfse/emissions", json=EMISSAO).json()
    urls = []

    def fake_pdf(self, url, ca_bundle, accept="application/pdf", timeout=120):
        urls.append((url, accept))
        return certs.BinaryResult(200, b"%PDF-1.7 danfse", "application/pdf")

    monkeypatch.setattr(certs.PfxSigner, "get_binary", fake_pdf)
    r = admin.get(f"/api/companies/{company}/nfse/documents/{em['nfse_id']}/pdf")
    assert r.status_code == 200 and r.content == b"%PDF-1.7 danfse" and r.headers["content-type"] == "application/pdf"
    assert CHAVE in r.headers["content-disposition"]
    # nota de produção restrita: busca no ADN de produção restrita, pela chave
    assert urls == [(f"https://adn.producaorestrita.nfse.gov.br/danfse/{CHAVE}", "application/pdf")]

    monkeypatch.setattr(certs.PfxSigner, "get_binary",
                        lambda self, url, ca, accept="application/pdf", timeout=120: certs.BinaryResult(
                            404, json.dumps({"Erros": [{"Codigo": "E404", "Descricao": "NFS-e não encontrada"}]}).encode(), "application/json"))
    r = admin.get(f"/api/companies/{company}/nfse/documents/{em['nfse_id']}/pdf")
    # o ADN não tem o PDF: o sistema gera o DANFSe a partir do XML autorizado
    assert r.status_code == 200 and r.content[:5] == b"%PDF-" and r.headers["x-danfse-origem"] == "SISTEMA"

    monkeypatch.setattr(certs.PfxSigner, "get_binary",
                        lambda self, url, ca, accept="application/pdf", timeout=120: certs.BinaryResult(
                            503, b"<html><body><h1>503 Service Unavailable</h1></body></html>", "text/html"))
    r = admin.get(f"/api/companies/{company}/nfse/documents/{em['nfse_id']}/pdf")
    assert r.status_code == 200 and r.headers["x-danfse-origem"] == "SISTEMA"


def test_simples_without_retention_omits_rate(admin, company):
    _setup(admin, company)  # optante ME/EPP, ISS pelo Simples (regApTribSN 1)
    url = f"/api/companies/{company}/nfse/emissions/preview"
    r = admin.post(url, json={**EMISSAO, "aliquota": "2.00"}).json()
    assert r["erros"] == [] and "<pAliq>" not in r["xml"]  # a SEFIN recusa com E0625
    r = admin.post(url, json={**EMISSAO, "aliquota": "2.00", "tp_ret_issqn": "2"}).json()
    assert r["erros"] == [] and "<pAliq>2.00</pAliq>" in r["xml"]
