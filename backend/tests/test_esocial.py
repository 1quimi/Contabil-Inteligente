"""eSocial e certificados.

Os testes usam um certificado autoassinado gerado na hora (nunca um certificado real) e substituem apenas a chamada
HTTP ao eSocial por respostas no formato oficial, para exercitar o fluxo sem transmitir nada.
"""
import datetime as dt
import re

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12
from cryptography.x509.oid import NameOID
from lxml import etree
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import get_engine
from app.esocial import eventos as E
from app.services import certificates as certs
from app.services.certificates import HttpResult
from tests.conftest import VALID_CNPJ

PFX_PASSWORD = "senha-do-teste-123"
DS = "http://www.w3.org/2000/09/xmldsig#"


def make_pfx(cnpj=VALID_CNPJ, days=365, password=PFX_PASSWORD, key_size=2048) -> tuple[bytes, x509.Certificate]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"EMPRESA TESTE LTDA:{cnpj}"),
                      x509.NameAttribute(NameOID.COUNTRY_NAME, "BR")])
    now = dt.datetime.now(dt.timezone.utc)
    # e-CNPJ ICP-Brasil: CNPJ no otherName 2.16.76.1.3.3 (OCTET STRING com o número)
    other = x509.OtherName(x509.ObjectIdentifier("2.16.76.1.3.3"), b"\x04\x0e" + cnpj.encode())
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([other]), critical=False)
            .sign(key, hashes.SHA256()))
    return pkcs12.serialize_key_and_certificates(b"teste", key, cert, None, BestAvailableEncryption(password.encode())), cert


def upload(client, data, password=PFX_PASSWORD, label="e-CNPJ Empresa Teste", company_id=None, expect=201):
    form = {"password": password, "label": label}
    if company_id:
        form["company_id"] = str(company_id)
    r = client.post("/api/certificates/pfx", files={"file": ("cert.pfx", data, "application/x-pkcs12")}, data=form)
    assert r.status_code == expect, r.text
    return r.json()


# ------------------------------------------------------------------ certificados

def test_certificate_upload_is_encrypted_and_secret_never_returned(admin, company):
    data, cert = make_pfx()
    upload(admin, data, password="errada", expect=422)
    upload(admin, b"x" * (70 * 1024), expect=422)
    c = upload(admin, data, company_id=company)
    assert c["documento"] == VALID_CNPJ and c["titular"] == "EMPRESA TESTE LTDA" and c["valido"]
    assert c["impressao_digital"] == cert.fingerprint(hashes.SHA1()).hex().upper()
    assert c["situacao"] == "válido" and c["empresa"]["id"] == company
    upload(admin, data, expect=409)  # repetido
    listed = admin.get("/api/certificates").json()
    body = str(listed)
    assert PFX_PASSWORD not in body and "pfx" not in {k for x in listed["certificados"] for k in x}
    assert listed["windows_disponivel"] is False
    # Arquivo e senha só existem criptografados no banco
    with get_engine().connect() as conn:
        pfx, pw = conn.execute(text("select pfx, password from certificates")).one()
        assert PFX_PASSWORD not in pw and len(pfx) > 1000
        assert conn.execute(text("select count(*) from audit_log where after::text like :p"),
                            {"p": f"%{PFX_PASSWORD}%"}).scalar() == 0
    # Uso registrado e imutável
    uses = admin.get(f"/api/certificates/{c['id']}/uses").json()["usos"]
    assert uses[0]["acao"] == "cadastro"
    with get_engine().connect() as conn, pytest.raises(DBAPIError):
        with conn.begin():
            conn.execute(text("delete from certificate_uses"))
    # Certificado do Windows: neste servidor (Linux) não há repositório do Windows
    r = admin.get("/api/certificates/windows")
    assert r.status_code == 422 and "Windows" in r.json()["detail"]
    # Desativar descarta arquivo e senha
    r = admin.post(f"/api/certificates/{c['id']}/deactivate")
    assert r.status_code == 200 and r.json()["ativo"] is False
    with get_engine().connect() as conn:
        assert conn.execute(text("select pfx is null and password is null from certificates")).scalar()


def test_certificate_expiry_alerts(admin):
    data, _ = make_pfx(days=10)
    c = upload(admin, data)
    assert c["alerta"] == "amber" and c["dias_restantes"] in (9, 10)
    alerts = admin.get("/api/certificates/alerts").json()["alertas"]
    assert [a["id"] for a in alerts] == [c["id"]]


def test_certificate_permissions():
    from app.models import Role
    from app.services.permissions import has_permission
    assert has_permission(Role.CONTADOR, "certificados.gerenciar") and not has_permission(Role.DP, "certificados.gerenciar")
    assert has_permission(Role.DP, "esocial.enviar") and not has_permission(Role.AUXILIAR, "esocial.ver")
    assert not has_permission(Role.CLIENTE, "esocial.gerar")


# ------------------------------------------------------------------ eSocial

def _company_ready(admin, company):
    r = admin.put(f"/api/companies/{company}", json={"razao_social": "Empresa Teste Ltda", "cnpj": VALID_CNPJ,
                                                      "regime_tributario": "LUCRO_PRESUMIDO", "cnae_principal": "6920601"})
    assert r.status_code == 200, r.text
    r = admin.put(f"/api/companies/{company}/payroll-settings",
                  json={"employer_inss_pct": "20", "rat_pct": "2", "fap": "1", "third_parties_pct": "5.8", "fgts_pct": "8"})
    assert r.status_code == 200, r.text


def _config(admin, company, cert_id=None, expect=200, **kw):
    body = {"environment": 2, "certificate_id": cert_id, "class_trib": "99", "fpas": "515", "cod_tercs": "0115",
            "cnpj_sindicato": "33.000.167/0001-01", "data_base": 5, "start_period": "2026-01", **kw}
    r = admin.put(f"/api/companies/{company}/esocial/config", json=body)
    assert r.status_code == expect, r.text
    return r.json()


def _employee(admin, company, **kw):
    body = {"registration": "001", "name": "Maria Souza", "cpf": "529.982.247-25", "admission_date": "2025-01-05",
            "birth_date": "1990-04-10", "job_title": "Analista", "cbo": "252210", "salary": "3000.00", **kw}
    r = admin.post(f"/api/companies/{company}/employees", json=body)
    assert r.status_code == 201, r.text
    return r.json()


ESOCIAL_DATA = {"sexo": "F", "raca_cor": "1", "est_civ": "1", "grau_instr": "09", "logradouro": "Rua das Flores",
                "numero": "100", "bairro": "Centro", "cep": "01001-000", "cod_municipio": "3550308", "uf": "sp",
                "dsc_jorn": "Segunda a sexta, das 8h às 17h, com 1h de intervalo", "tp_jornada": "2"}


def _gen(admin, company, expect=201, **body):
    r = admin.post(f"/api/companies/{company}/esocial/generate", json=body)
    assert r.status_code == expect, r.text
    return r.json()


def _all_valid(res):
    bad = [(e["tipo"], e["erros"]) for e in res["eventos"] if e["situacao"] != "PENDENTE"]
    assert not bad, bad


def test_config_required_and_production_confirmation(admin, company):
    cfg = admin.get(f"/api/companies/{company}/esocial/config").json()
    assert cfg["ambiente"] == 2 and len(cfg["pendencias"]) >= 4
    r = admin.post(f"/api/companies/{company}/esocial/generate", json={"tipo": "TABELAS"})
    assert r.status_code == 422 and "configuração" in r.json()["detail"]
    _company_ready(admin, company)
    _config(admin, company, environment=1, expect=422)
    assert _config(admin, company, environment=1, confirm_production=True)["ambiente"] == 1
    r = admin.post(f"/api/companies/{company}/esocial/send", json={})
    assert r.status_code == 422 and "certificado" in r.json()["detail"]


def test_union_cnpj_is_optional_in_config_and_required_only_for_admission(admin, company):
    _company_ready(admin, company)
    cfg = _config(admin, company, cnpj_sindicato="", data_base=None)  # empresa sem o dado não fica travada
    assert cfg["cnpj_sindicato"] is None and not any("sindicato" in p for p in cfg["pendencias"])
    _config(admin, company, cnpj_sindicato="11.111.111/1111-11", expect=422)  # dígitos verificadores errados
    _gen(admin, company, tipo="TABELAS")  # tabelas não dependem do sindicato
    e = _employee(admin, company)
    r = admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json=ESOCIAL_DATA)
    assert any("sindicato" in p for p in r.json()["pendencias"])
    r = admin.post(f"/api/companies/{company}/esocial/generate", json={"tipo": "S-2200", "id": e["id"]})
    assert r.status_code == 422 and "sindicato" in r.json()["detail"]
    r = admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial",
                  json={**ESOCIAL_DATA, "cnpj_sindicato": "33.000.167/0001-01"})
    assert r.json()["pendencias"] == []
    res = _gen(admin, company, tipo="S-2200", id=e["id"])
    assert "<cnpjSindCategProf>33000167000101</cnpjSindCategProf>" in admin.get(
        f"/api/companies/{company}/esocial/events/{res['eventos'][0]['id']}/xml").text


def test_events_generated_from_registry_and_payroll_are_schema_valid(admin, company):
    _company_ready(admin, company)
    _config(admin, company)
    tables = _gen(admin, company, tipo="TABELAS")
    _all_valid(tables)
    types = [e["tipo"] for e in tables["eventos"]]
    assert types[:3] == ["S-1000", "S-1005", "S-1020"] and types.count("S-1010") > 30

    e = _employee(admin, company)
    socio = _employee(admin, company, registration="900", name="Carlos Sócio", cpf="390.533.447-05", kind="SOCIO",
                      job_title="Sócio administrador", salary="5000", admission_date="2020-01-01")
    pend = admin.get(f"/api/companies/{company}/esocial/pending").json()["pendentes"]
    adm = next(p for p in pend if p["tipo"] == "S-2200")
    assert "sexo" in adm["pendencias"]
    # sócio (723): o S-2300 é obrigatório para as categorias 721 a 723
    tsv = next(p for p in pend if p["tipo"] == "S-2300" and p["id"] == socio["id"])
    assert "sexo" in tsv["pendencias"]
    r = _gen(admin, company, expect=422, tipo="S-2200", id=e["id"])
    assert "Complete o cadastro" in r["detail"]
    r = admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json={**ESOCIAL_DATA, "uf": "XX"})
    assert r.status_code == 422
    r = admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json=ESOCIAL_DATA)
    assert r.status_code == 200 and r.json()["pendencias"] == [] and r.json()["esocial"]["cep"] == "01001000"
    admin.post(f"/api/companies/{company}/employees/{e['id']}/dependents",
               json={"name": "João Souza", "relation": "FILHO", "birth_date": "2015-05-01", "cpf": "111.444.777-35"})
    _all_valid(_gen(admin, company, tipo="S-2200", id=e["id"]))

    # Alteração salarial e afastamento com motivo do eSocial
    admin.post(f"/api/companies/{company}/employees/{e['id']}/contract-changes",
               json={"date": "2026-02-01", "salary": "3300", "reason": "Reajuste anual"})
    r = admin.post(f"/api/companies/{company}/employees/{e['id']}/leave",
                   json={"date": "2026-02-10", "afastado": True, "reason": "Atestado", "cod_mot_afast": "99"})
    assert r.status_code == 422
    admin.post(f"/api/companies/{company}/employees/{e['id']}/leave",
               json={"date": "2026-02-10", "afastado": True, "reason": "Atestado médico", "cod_mot_afast": "03"})
    admin.post(f"/api/companies/{company}/employees/{e['id']}/leave",
               json={"date": "2026-02-25", "afastado": False, "reason": "Retorno ao trabalho"})
    pend = [p for p in admin.get(f"/api/companies/{company}/esocial/pending").json()["pendentes"] if p["tipo"] != "S-2300"]
    assert [p["tipo"] for p in pend] == ["S-2206", "S-2230", "S-2230"]
    for p in pend:
        _all_valid(_gen(admin, company, tipo=p["tipo"], id=p["id"]))
    assert [p["tipo"] for p in admin.get(f"/api/companies/{company}/esocial/pending").json()["pendentes"]] == ["S-2300"]

    # Folha de março com outros proventos e descontos -> S-1200, S-1210, S-1299
    run = admin.post(f"/api/companies/{company}/payroll-runs",
                     json={"kind": "MENSAL", "competence": "2026-03-01", "payment_date": "2026-04-05"}).json()
    r = admin.put(f"/api/companies/{company}/payroll-runs/{run['id']}/payslips/{e['id']}",
                  json={"inputs": {"horas_extras_50": "10", "faltas_dias": "1", "vale_transporte_custo": "300",
                                   "outros_proventos": [{"descricao": "Prêmio", "valor": "200", "inss": False, "irrf": True,
                                                         "fgts": False}],
                                   "outros_descontos": [{"descricao": "Convênio", "valor": "50"}]}})
    assert r.status_code == 200, r.text
    _gen(admin, company, expect=422, tipo="S-1200", periodo="2026-03")  # cálculo ainda aberto
    assert admin.post(f"/api/companies/{company}/payroll-runs/{run['id']}/close").status_code == 200
    rem = _gen(admin, company, tipo="S-1200", periodo="2026-03")
    _all_valid(rem)
    assert len(rem["eventos"]) == 2  # empregada e sócio
    maria = next(x for x in rem["eventos"] if "Maria" in x["descricao"])
    ev = admin.get(f"/api/companies/{company}/esocial/events/{maria['id']}/xml")
    assert ev.status_code == 200 and b"<codRubr>OP010</codRubr>" in ev.content and b"<codRubr>OD</codRubr>" in ev.content
    _all_valid(_gen(admin, company, tipo="S-1210", periodo="2026-04"))
    fech = _gen(admin, company, tipo="S-1299", periodo="2026-03")
    _all_valid(fech)
    xml = admin.get(f"/api/companies/{company}/esocial/events/{fech['eventos'][0]['id']}/xml").content
    assert b"<transDCTFWeb>S</transDCTFWeb>" in xml  # pede a transmissão imediata da DCTFWeb (padrão)
    # Gerar de novo substitui o anterior ainda não enviado; sem a transmissão automática da DCTFWeb
    again = _gen(admin, company, tipo="S-1299", periodo="2026-03", transmitir_dctfweb=False)
    _all_valid(again)
    assert b"transDCTFWeb" not in admin.get(f"/api/companies/{company}/esocial/events/{again['eventos'][0]['id']}/xml").content
    events = admin.get(f"/api/companies/{company}/esocial/events?tipo=S-1299").json()["eventos"]
    assert [x["id"] for x in events] == [again["eventos"][0]["id"]]
    subst = admin.get(f"/api/companies/{company}/esocial/events?situacao=SUBSTITUIDO&tipo=S-1299").json()["eventos"]
    assert len(subst) == 1


def test_termination_event(admin, company):
    _company_ready(admin, company)
    _config(admin, company)
    e = _employee(admin, company, admission_date="2024-03-01")
    admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json=ESOCIAL_DATA)
    run = admin.post(f"/api/companies/{company}/payroll-runs",
                     json={"kind": "RESCISAO", "payment_date": "2026-03-30",
                           "params": {"employee_id": e["id"], "data_desligamento": "2026-03-20", "tipo": "SEM_JUSTA_CAUSA",
                                      "aviso": "INDENIZADO"}}).json()
    _gen(admin, company, expect=422, tipo="S-2299", id=run["id"])
    assert admin.post(f"/api/companies/{company}/payroll-runs/{run['id']}/close").status_code == 200
    pend = admin.get(f"/api/companies/{company}/esocial/pending").json()["pendentes"]
    assert {"tipo": "S-2299", "id": run["id"], "descricao": "Desligamento de Maria Souza"} in pend
    res = _gen(admin, company, tipo="S-2299", id=run["id"])
    _all_valid(res)
    xml = admin.get(f"/api/companies/{company}/esocial/events/{res['eventos'][0]['id']}/xml").content
    assert b"<mtvDeslig>02</mtvDeslig>" in xml and b"<dtProjFimAPI>2026-04-25</dtProjFimAPI>" in xml


# ------------------------------------------------------------------ assinatura, envio e consulta

def test_signature_is_valid_xmldsig(admin):
    from signxml import XMLVerifier
    data, cert = make_pfx()
    c = upload(admin, data)
    from app.db import get_db
    from app.models import Certificate
    gen = get_db()
    db = next(gen)
    signer = certs.signer_for(db.get(Certificate, c["id"]))
    gen.close()
    xml = E.s1299("ID1112223330000002026010112000000001", 2, {"tpInsc": 1, "nrInsc": "11222333"},
                  {"indApuracao": 1, "perApur": "2026-01", "evtRemun": False, "evtPgtos": False})
    signed = signer.sign(xml)
    assert E.validate_event("S-1299", signed, signed=True) == []
    root = etree.fromstring(signed)
    sig = root[-1]
    assert sig.tag == f"{{{DS}}}Signature"
    assert sig.find(f".//{{{DS}}}SignatureMethod").get("Algorithm").endswith("rsa-sha256")
    assert sig.find(f".//{{{DS}}}CanonicalizationMethod").get("Algorithm") == certs.C14N
    assert sig.find(f".//{{{DS}}}Reference").get("URI") == ""
    XMLVerifier().verify(signed, x509_cert=cert)


def _response(cd, desc, body=""):
    return (f'<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
            f'<eSocial xmlns="http://www.esocial.gov.br/schema/lote/eventos/envio/retornoEnvio/v1_1_0">'
            f'<retornoEnvioLoteEventos><status><cdResposta>{cd}</cdResposta><descResposta>{desc}</descResposta></status>'
            f'{body}</retornoEnvioLoteEventos></eSocial></s:Body></s:Envelope>')


def test_send_and_query_batch(admin, company, monkeypatch):
    from signxml import XMLVerifier
    _company_ready(admin, company)
    data, cert = make_pfx()
    c = upload(admin, data, company_id=company)
    _config(admin, company, cert_id=c["id"])
    tables = _gen(admin, company, tipo="TABELAS")
    e = _employee(admin, company)
    admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json=ESOCIAL_DATA)
    adm = _gen(admin, company, tipo="S-2200", id=e["id"])["eventos"][0]

    calls = []

    def fake_post(self, url, body, headers, ca_bundle, timeout=120):
        calls.append({"url": url, "body": body, "headers": headers})
        if "enviarloteeventos" in url:
            if len(calls) == 1:
                raise ConnectionError("sem rede")
            return HttpResult(200, _response(201, "Lote Recebido com Sucesso.",
                                             f"<dadosRecepcaoLote><protocoloEnvio>1.2.202612.000000{len(calls)}</protocoloEnvio>"
                                             "</dadosRecepcaoLote>"))
        ids = list(dict.fromkeys(re.findall(rb'<evento Id="(ID[0-9]+)"', calls[-2]["body"])))
        evs = "".join(
            f'<evento Id="{i.decode()}"><retornoEvento><eSocial><retornoEvento><processamento>'
            f'<cdResposta>{"401" if n == 0 else "201"}</cdResposta><descResposta>x</descResposta>'
            + ('<ocorrencias><ocorrencia><codigo>1234</codigo><descricao>Falha de teste</descricao></ocorrencia></ocorrencias>'
               if n == 0 else '') +
            f'</processamento>{"" if n == 0 else f"<recibo><nrRecibo>1.1.000000000000000{n}</nrRecibo></recibo>"}'
            f'</retornoEvento></eSocial></retornoEvento></evento>' for n, i in enumerate(ids))
        return HttpResult(200, _response(201, "Lote processado", f"<retornoEventos>{evs}</retornoEventos>"))

    monkeypatch.setattr(certs.PfxSigner, "post", fake_post)
    base = f"/api/companies/{company}/esocial"

    # 1ª tentativa: falha de rede -> lote com erro, eventos continuam pendentes (já assinados)
    r = admin.post(f"{base}/send", json={})
    assert r.status_code == 200 and r.json()["lotes"][0]["situacao"] == "ERRO" and "sem rede" in r.json()["lotes"][0]["mensagem"]
    assert calls[0]["url"].startswith("https://webservices.producaorestrita.esocial.gov.br/")
    assert "EnviarLoteEventos" in calls[0]["headers"]["SOAPAction"]

    # 2ª tentativa: só o grupo 1 (tabelas) é enviado
    r = admin.post(f"{base}/send", json={})
    lote = r.json()["lotes"][0]
    assert lote["situacao"] == "ENVIADO" and lote["grupo"] == 1 and lote["protocolo"].startswith("1.2.")
    body = etree.fromstring(calls[-1]["body"])
    lote_xml = body.xpath("//*[local-name()='eSocial' and namespace-uri()='http://www.esocial.gov.br/schema/lote/eventos/envio/v1_1_1']")[0]
    assert E.validate(etree.tostring(lote_xml), "comunicacao/EnvioLoteEventos-v1_1_1.xsd") == []
    assert lote_xml.xpath("string(.//*[local-name()='ideTransmissor']/*[local-name()='nrInsc'])") == VALID_CNPJ
    sent_events = lote_xml.xpath(".//*[local-name()='evento']/*")
    assert len(sent_events) == len(tables["eventos"])
    # O evento extraído do lote (sem as declarações de namespace do envelope SOAP) mantém a assinatura válida
    for sent in (sent_events[0], sent_events[-1]):
        ev_doc = etree.fromstring(etree.tostring(sent))
        etree.cleanup_namespaces(ev_doc)
        XMLVerifier().verify(etree.tostring(ev_doc), x509_cert=cert)

    # Grupo 2 espera o processamento do grupo 1
    r = admin.post(f"{base}/send", json={})
    assert r.status_code == 422 and "aguardando processamento" in r.json()["detail"]
    _gen(admin, company, expect=409, tipo="TABELAS")  # já transmitido

    q = admin.post(f"{base}/batches/{lote['id']}/query")
    assert q.status_code == 200, q.text
    qb = q.json()
    assert qb["situacao"] == "PROCESSADO"
    st = [x["situacao"] for x in qb["eventos"]]
    assert st[0] == "REJEITADO" and set(st[1:]) == {"ACEITO"}
    assert qb["eventos"][0]["erros"] == ["[1234] Falha de teste"] and qb["eventos"][1]["recibo"].startswith("1.1.")
    assert "ConsultarLoteEventos" in calls[-1]["headers"]["SOAPAction"]
    assert calls[-1]["url"].endswith("WsConsultarLoteEventos.svc")
    assert admin.post(f"{base}/batches/{lote['id']}/query").status_code == 422  # já processado

    # Agora o grupo 2 pode ir
    r = admin.post(f"{base}/send", json={})
    assert r.json()["lotes"][0]["grupo"] == 2
    ev = admin.get(f"{base}/events/{adm['id']}").json()
    assert ev["situacao"] == "ENVIADO" and ev["assinado"]

    # XML de evento transmitido não pode ser alterado nem excluído
    with get_engine().connect() as conn:
        for sql in ("update esocial_events set xml = 'x' where status = 'ACEITO'", "delete from esocial_events"):
            with pytest.raises(DBAPIError):
                with conn.begin():
                    conn.execute(text(sql))
    usos = [u["acao"] for u in admin.get(f"/api/certificates/{c['id']}/uses").json()["usos"]]
    assert {"assinatura", "transmissao", "consulta"} <= set(usos)


def test_ecnpj_belongs_to_its_own_company_even_if_another_was_selected(admin, company):
    """Cenário do usuário: o e-CNPJ da empresa B cadastrado com a empresa A selecionada. O certificado fica com B, a tela
    de NFS-e de B já o usa sem precisar escolher, e A continua sem acesso a ele."""
    from tests.conftest import create_company
    b = create_company(admin, cnpj="11444777000161", razao_social="Empresa B Ltda")
    data, _ = make_pfx(cnpj="11444777000161")
    c = upload(admin, data, company_id=company)  # selecionada: a empresa A
    assert c["empresa"]["id"] == b
    cfg = admin.get(f"/api/companies/{b}/nfse/config").json()
    assert cfg["certificado"]["id"] == c["id"]
    assert [x["id"] for x in admin.get(f"/api/companies/{b}/nfse/certificates").json()["certificados"]] == [c["id"]]
    assert [x["id"] for x in admin.get(f"/api/companies/{b}/esocial/certificates").json()["certificados"]] == [c["id"]]
    assert admin.get(f"/api/companies/{company}/nfse/config").json()["certificado"] is None
    assert c["id"] not in [x["id"] for x in admin.get(f"/api/companies/{company}/esocial/certificates").json()["certificados"]]
