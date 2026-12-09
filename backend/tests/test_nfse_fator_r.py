"""NFS-e do Ambiente Nacional (ADN) e Fator R.

O ADN é imitado só na chamada HTTP (GET com TLS mútuo), respondendo no formato da API do contribuinte: JSON com
StatusProcessamento e LoteDFe, XML em gzip + base64, até 50 documentos por consulta e 404 no fim da fila.
"""
import base64
import gzip
import io
import json
import zipfile
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

from app.services import certificates as certs
from app.services.certificates import HttpResult
from tests.conftest import VALID_CNPJ, create_company
from tests.test_esocial import make_pfx, upload
from tests.test_esocial_import import CNPJ_C, _retarget
from tests.test_payroll_import import _source, _upload

NS = "http://www.sped.fazenda.gov.br/nfse"
OUTRO = "11444777000161"


def chave(n: int) -> str:
    return f"3550308{n:043d}"


def nfse_xml(n: int, comp: str, valor: str, emit=VALID_CNPJ, toma=OUTRO, iss="0") -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?><NFSe xmlns="{NS}" versao="1.00"><infNFSe Id="NFS{chave(n)}">'
            f"<xLocEmi>São Paulo</xLocEmi><nNFSe>{n}</nNFSe><cLocIncid>3550308</cLocIncid><dhProc>{comp}-11T10:00:00-03:00</dhProc>"
            f"<emit><CNPJ>{emit}</CNPJ><xNome>Prestador {emit[:4]}</xNome></emit>"
            f"<valores><vBC>{valor}</vBC><vISSQN>{iss}</vISSQN><vLiq>{valor}</vLiq></valores>"
            f'<DPS versao="1.00"><infDPS Id="DPS{n:042d}"><tpAmb>1</tpAmb><dhEmi>{comp}-10T09:00:00-03:00</dhEmi>'
            f"<dCompet>{comp}-10</dCompet><prest><CNPJ>{emit}</CNPJ></prest><toma><CNPJ>{toma}</CNPJ><xNome>Tomador {toma[:4]}</xNome></toma>"
            f"<serv><cServ><cTribNac>171901</cTribNac><xDescServ>Consultoria em gestão</xDescServ></cServ></serv>"
            f"<valores><vServPrest><vServ>{valor}</vServ></vServPrest></valores></infDPS></DPS></infNFSe></NFSe>")


def event_xml(n: int, code="101101") -> str:
    return (f'<evento xmlns="{NS}" versao="1.00"><infEvento Id="EVT{chave(n)}{code}001"><pedRegEvento versao="1.00">'
            f'<infPedReg Id="PRE{chave(n)}{code}001"><tpAmb>1</tpAmb><verAplic>1</verAplic><dhEvento>2026-04-20T10:00:00-03:00</dhEvento>'
            f"<CNPJAutor>{VALID_CNPJ}</CNPJAutor><chNFSe>{chave(n)}</chNFSe><nPedRegEvento>1</nPedRegEvento>"
            f"<e{code}><xDesc>Cancelamento de NFS-e</xDesc><cMotivo>1</cMotivo><xMotivo>Erro na emissão</xMotivo></e{code}>"
            f"</infPedReg></pedRegEvento></infEvento></evento>")


def gz(xml: str) -> str:
    return base64.b64encode(gzip.compress(xml.encode())).decode()


class FakeADN:
    def __init__(self, docs: list[tuple[str, str]]):
        self.docs = [(i, *d) for i, d in enumerate(docs, 1)]  # (NSU, tipo, xml)
        self.urls: list[str] = []
        self.limit = False

    def get(self, url, ca_bundle, timeout=120):
        self.urls.append(url)
        if self.limit:
            return HttpResult(429, "")
        u = urlparse(url)
        assert u.path.startswith("/contribuintes/DFe/") and parse_qs(u.query) == {"cnpjConsulta": [VALID_CNPJ], "lote": ["true"]}
        nsu = int(u.path.rsplit("/", 1)[1])
        lote = [{"NSU": n, "ChaveAcesso": None, "TipoDocumento": t, "TipoEvento": None, "ArquivoXml": gz(x),
                 "DataHoraGeracao": "2026-05-01T10:00:00"} for n, t, x in self.docs if n > nsu][:50]
        if not lote:
            return HttpResult(404, json.dumps({"StatusProcessamento": "NENHUM_DOCUMENTO_LOCALIZADO", "LoteDFe": [], "Alertas": [],
                                               "Erros": [{"Codigo": "E2220", "Descricao": "Nenhum documento localizado"}]}))
        return HttpResult(200, json.dumps({"StatusProcessamento": "DOCUMENTOS_LOCALIZADOS", "LoteDFe": lote, "Alertas": [], "Erros": []}))


def _simples(admin, company, abertura="2020-01-01"):
    r = admin.put(f"/api/companies/{company}", json={"razao_social": "Empresa Teste Ltda", "cnpj": VALID_CNPJ,
                                                     "regime_tributario": "SIMPLES_NACIONAL", "data_abertura": abertura})
    assert r.status_code == 200, r.text


def _months(n_from=(2025, 5), count=12) -> list[str]:
    y, m = n_from
    out = []
    for _ in range(count):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def test_sync_nfse_from_national_environment(admin, company, monkeypatch):
    _simples(admin, company)
    base = f"/api/companies/{company}/nfse"
    r = admin.post(f"{base}/sync")
    assert r.status_code == 422 and "certificado" in r.json()["detail"]
    other, _ = make_pfx(cnpj=OUTRO)
    oc = upload(admin, other, label="Outra empresa")
    assert admin.put(f"{base}/config", json={"environment": 1, "certificate_id": oc["id"]}).status_code == 200
    r = admin.post(f"{base}/sync")
    assert r.status_code == 422 and "mesma raiz" in r.json()["detail"]
    data, _ = make_pfx()
    c = upload(admin, data, company_id=company)
    admin.put(f"{base}/config", json={"environment": 1, "certificate_id": c["id"]})

    docs = [("EVENTO", event_xml(1))]  # o cancelamento chega antes da nota
    docs += [("NFSE", nfse_xml(i, comp, "1000.00", iss="20.00")) for i, comp in enumerate(_months() * 5, 1)]  # 60 notas
    docs += [("NFSE", nfse_xml(900, "2026-04", "350.00", emit=OUTRO, toma=VALID_CNPJ)),  # serviço tomado
             ("EVENTO", event_xml(13, "105102"))]
    fake = FakeADN(docs)
    monkeypatch.setattr(certs.PfxSigner, "get", fake.get)
    r = admin.post(f"{base}/sync")
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["novas"] == 61 and res["eventos"] == 2 and res["concluido"] and res["ultimo_nsu"] == 63
    assert fake.urls[0] == f"https://adn.nfse.gov.br/contribuintes/DFe/0?cnpjConsulta={VALID_CNPJ}&lote=true"
    assert len(fake.urls) == 2  # 50 + 13: o segundo lote veio incompleto, fim da fila

    docs_ = admin.get(f"{base}/documents", params={"start": "2025-01-01", "end": "2026-12-31"}).json()
    by_num = {d["numero"]: d for d in docs_["notas"]}
    assert by_num["1"]["situacao"] == "CANCELADA" and by_num["13"]["situacao"] == "SUBSTITUIDA"
    assert by_num["900"]["direcao"] == "RECEBIDA" and by_num["1"]["direcao"] == "EMITIDA"
    assert by_num["1"]["tomador"] == {"documento": OUTRO, "nome": "Tomador 1144"} and by_num["1"]["valor_iss"] == "20.00"
    may = next(m for m in docs_["meses"] if m["competencia"] == "2025-05-01")
    assert Decimal(may["emitidas"]) == Decimal("3000.00") and may["qtd_emitidas"] == 3  # 5 notas, 2 canceladas
    apr = next(m for m in docs_["meses"] if m["competencia"] == "2026-04-01")
    assert Decimal(apr["recebidas"]) == Decimal("350.00")

    # nada novo: 404 encerra sem erro; limite de consultas: espera e não insiste
    r = admin.post(f"{base}/sync").json()
    assert r["novas"] == 0 and r["concluido"] and r["situacao"] == "OK"
    fake.limit = True
    r = admin.post(f"{base}/sync").json()
    assert r["situacao"] == "AGUARDANDO"
    r = admin.post(f"{base}/sync")
    assert r.status_code == 429
    cfg = admin.get(f"{base}/config").json()
    assert cfg["contagem"] == {"EMITIDA": 60, "RECEBIDA": 1} and cfg["ultimo_nsu"] == 63
    uses = admin.get(f"/api/certificates/{c['id']}/uses").json()
    assert any("NFS-e nacional: 61 nota(s)" in (u.get("detalhe") or "") for u in uses["usos"])


def test_import_nfse_xml_files(admin, company):
    _simples(admin, company)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.xml", nfse_xml(1, "2026-03", "500.00"))
        zf.writestr("b.xml", nfse_xml(2, "2026-03", "700.00"))
        zf.writestr("leia.txt", "ignorado")
    bad = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><NFSe>&e;</NFSe>'
    r = admin.post(f"/api/companies/{company}/nfse/files", files=[
        ("files", ("notas.zip", buf.getvalue(), "application/zip")),
        ("files", ("c.xml", event_xml(2).encode(), "text/xml")),
        ("files", ("outra.xml", nfse_xml(3, "2026-03", "1.00", emit=OUTRO, toma=CNPJ_C).encode(), "text/xml")),
        ("files", ("x.xml", bad, "text/xml")), ("files", ("abrasf.xml", b"<CompNfse><Nfse/></CompNfse>", "text/xml"))])
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["novas"] == 2 and res["eventos"] == 1 and res["outra_empresa"] == 1 and len(res["erros"]) == 2
    assert any("padrão nacional" in e for e in res["erros"])
    again = admin.post(f"/api/companies/{company}/nfse/files", files=[("files", ("notas.zip", buf.getvalue(), "application/zip"))])
    assert again.json()["existentes"] == 2
    notas = admin.get(f"/api/companies/{company}/nfse/documents", params={"start": "2026-03-01", "end": "2026-03-31"}).json()
    assert [n["situacao"] for n in notas["notas"]] == ["NORMAL", "CANCELADA"]
    xml = admin.get(f"/api/companies/{company}/nfse/documents/{notas['notas'][0]['id']}/xml")
    assert xml.status_code == 200 and "<nNFSe>1</nNFSe>" in xml.text


def _nfse_month(admin, company, comps, valor):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i, comp in enumerate(comps, 1):
            zf.writestr(f"{i}.xml", nfse_xml(i, comp, valor))
    r = admin.post(f"/api/companies/{company}/nfse/files", files=[("files", ("n.zip", buf.getvalue(), "application/zip"))])
    assert r.json()["novas"] == len(comps)


def test_fator_r_uses_payroll_and_nfse(admin, company):
    _simples(admin, company)
    admin.put(f"/api/companies/{company}/payroll-settings",
              json={"employer_inss_pct": "0", "rat_pct": "0", "fap": "1", "third_parties_pct": "0", "fgts_pct": "8"})
    emp = admin.post(f"/api/companies/{company}/employees", json={
        "registration": "001", "name": "Maria Souza", "cpf": "529.982.247-25", "admission_date": "2025-01-05",
        "birth_date": "1990-04-10", "job_title": "Analista", "cbo": "252210", "salary": "3000.00"})
    assert emp.status_code == 201, emp.text
    admin.post(f"/api/companies/{company}/employees", json={
        "registration": "S-1", "name": "Carlos Sócio", "cpf": "390.533.447-05", "kind": "SOCIO", "admission_date": "2020-01-01",
        "birth_date": "1980-02-03", "job_title": "Sócio administrador", "salary": "5000.00"})
    run = admin.post(f"/api/companies/{company}/payroll-runs",
                     json={"kind": "MENSAL", "competence": "2026-03-01", "payment_date": "2026-04-05"}).json()
    assert admin.post(f"/api/companies/{company}/payroll-runs/{run['id']}/close").status_code == 200
    _nfse_month(admin, company, _months(), "30000.00")  # receita de 30 mil em cada mês de 05/2025 a 04/2026
    for comp in _months():
        if comp != "2026-03":
            r = admin.put(f"/api/companies/{company}/fator-r/months/{comp}", json={"folha": "8240.00", "observacao": "Folha do sistema anterior"})
            assert r.status_code == 200, r.text

    fr = admin.get(f"/api/companies/{company}/fator-r", params={"pa": "2026-05"}).json()
    march = next(m for m in fr["meses"] if m["competencia"] == "2026-03-01")
    assert march["fonte_folha"] == "SISTEMA" and Decimal(march["folha"]) == Decimal("8240.00")  # 3.000 + 5.000 + FGTS 240
    assert march["fonte_receita"] == "NFSE" and fr["fonte_receita"] == "NFSE"
    assert Decimal(fr["folha_12"]) == Decimal("98880.00") and Decimal(fr["receita_12"]) == Decimal("360000.00")
    assert Decimal(fr["fator_r"]) == Decimal("27.47") and fr["anexo"] == "V"
    assert Decimal(fr["folha_faltante"]) == Decimal("1920.00") and len(fr["historico"]) == 13
    assert not fr["avisos"]

    admin.put(f"/api/companies/{company}/fator-r/months/2026-04", json={"folha": "8240.00", "receita": "20000.00"})
    fr = admin.get(f"/api/companies/{company}/fator-r", params={"pa": "2026-05"}).json()
    assert fr["anexo"] == "III" and Decimal(fr["folha_faltante"]) == 0  # 98.880 / 350.000 = 28,25%
    # removendo o ajuste, volta a valer o apurado
    admin.put(f"/api/companies/{company}/fator-r/months/2026-04", json={"folha": None, "receita": None})
    fr = admin.get(f"/api/companies/{company}/fator-r", params={"pa": "2026-05"}).json()
    assert next(m for m in fr["meses"] if m["competencia"] == "2026-04-01")["fonte_folha"] is None

    fr = admin.get(f"/api/companies/{company}/fator-r", params={"pa": "2026-05", "fonte": "CONTABIL"}).json()
    # as notas importadas geram os lançamentos de receita: a contabilidade mostra o mesmo faturamento das NFS-e
    assert Decimal(fr["receita_12"]) == Decimal("360000.00") and fr["fonte_receita"] == "CONTABIL"


def test_fator_r_start_of_activity(admin, company):
    _simples(admin, company, abertura="2026-03-15")
    _nfse_month(admin, company, ["2026-03", "2026-04", "2026-04"], "10000.00")
    admin.put(f"/api/companies/{company}/fator-r/months/2026-03", json={"folha": "3000"})
    admin.put(f"/api/companies/{company}/fator-r/months/2026-04", json={"folha": "5000"})
    fr = admin.get(f"/api/companies/{company}/fator-r", params={"pa": "2026-03"}).json()
    assert [m["competencia"] for m in fr["meses"]] == ["2026-03-01"] and Decimal(fr["fator_r"]) == Decimal("30.00")
    fr = admin.get(f"/api/companies/{company}/fator-r", params={"pa": "2026-05"}).json()
    assert [m["competencia"] for m in fr["meses"]] == ["2026-03-01", "2026-04-01"]
    assert Decimal(fr["fator_r"]) == Decimal("26.67") and "Início de atividade" in fr["regra"]
    assert admin.get(f"/api/companies/{company}/fator-r", params={"pa": "2026-02"}).status_code == 422


def test_fator_r_with_payroll_imported_from_esocial(admin, company):
    _source(admin, company)  # folha de 03/2026 calculada e enviada pelo "sistema anterior"
    src = admin.get(f"/api/companies/{company}/fator-r", params={"pa": "2026-04"}).json()
    src_march = next(m for m in src["meses"] if m["competencia"] == "2026-03-01")
    expected = Decimal(src_march["detalhe_folha"]["remuneracao"]) + Decimal(src_march["detalhe_folha"]["fgts"])
    z = create_company(admin, cnpj=CNPJ_C, razao_social="Empresa C Ltda")
    events = {}
    for ev in admin.get(f"/api/companies/{company}/esocial/events").json()["eventos"]:
        events[ev["event_id"]] = admin.get(f"/api/companies/{company}/esocial/events/{ev['id']}/xml").text
    _upload(admin, z, _retarget(events, CNPJ_C))
    admin.post(f"/api/companies/{z}/esocial/import/apply")
    fr = admin.get(f"/api/companies/{z}/fator-r", params={"pa": "2026-04", "fonte": "CONTABIL"}).json()
    march = next(m for m in fr["meses"] if m["competencia"] == "2026-03-01")
    assert march["fonte_folha"] == "ESOCIAL" and Decimal(march["folha"]) == expected and expected > 8000
