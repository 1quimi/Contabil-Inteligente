"""Importação do que já existe no eSocial.

Os eventos "existentes no eSocial" são gerados pelo próprio sistema numa empresa de origem e servidos por uma imitação
dos serviços de consulta/download (só a chamada HTTP é substituída), no formato dos XSDs oficiais de retorno.
"""
import io
import re
import zipfile
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import get_engine
from app.esocial import download as D
from app.config import get_settings
from app.services import certificates as certs
from app.services import esocial_import as imp
from app.services.certificates import HttpResult
from tests.conftest import VALID_CNPJ, create_company
from tests.test_esocial import ESOCIAL_DATA, _company_ready, _config, _employee, _gen, make_pfx, upload

CNPJ_B = "11444777000161"
CNPJ_C = "45997418000153"
RET_ID = "http://www.esocial.gov.br/schema/consulta/identificadores-eventos/retorno/v1_0_0"
RET_DL = "http://www.esocial.gov.br/schema/download/solicitacao/retorno/v1_0_0"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 15, 10, 0, tzinfo=imp.BRT)

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Relógio fixo fora dos dias 1 a 7 (o serviço de download do eSocial não funciona nesses dias)."""
    c = Clock()
    monkeypatch.setattr(imp, "_brt_now", c)
    return c


def _source_events(admin, company) -> dict[str, str]:
    """Gera, na empresa de origem, eventos reais (tabelas, trabalhador e folha) e devolve {Id: XML}."""
    _company_ready(admin, company)
    _config(admin, company)
    _gen(admin, company, tipo="TABELAS")
    e = _employee(admin, company, registration="A-77")
    admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json=ESOCIAL_DATA)
    admin.post(f"/api/companies/{company}/employees/{e['id']}/dependents",
               json={"name": "João Souza", "relation": "FILHO", "birth_date": "2015-05-01", "cpf": "111.444.777-35"})
    _gen(admin, company, tipo="S-2200", id=e["id"])
    admin.post(f"/api/companies/{company}/employees/{e['id']}/contract-changes",
               json={"date": "2026-02-01", "salary": "3300", "reason": "Reajuste anual"})
    admin.post(f"/api/companies/{company}/employees/{e['id']}/leave",
               json={"date": "2026-02-10", "afastado": True, "reason": "Atestado médico", "cod_mot_afast": "03"})
    admin.post(f"/api/companies/{company}/employees/{e['id']}/leave",
               json={"date": "2026-02-25", "afastado": False, "reason": "Retorno ao trabalho"})
    for p in admin.get(f"/api/companies/{company}/esocial/pending").json()["pendentes"]:
        _gen(admin, company, tipo=p["tipo"], id=p["id"])
    run = admin.post(f"/api/companies/{company}/payroll-runs",
                     json={"kind": "MENSAL", "competence": "2026-03-01", "payment_date": "2026-04-05"}).json()
    admin.put(f"/api/companies/{company}/payroll-runs/{run['id']}/payslips/{e['id']}",
              json={"inputs": {"horas_extras_50": "10", "outros_proventos": [{"descricao": "Prêmio", "valor": "200", "inss": False,
                                                                              "irrf": True, "fgts": False}]}})
    admin.post(f"/api/companies/{company}/payroll-runs/{run['id']}/close")
    _gen(admin, company, tipo="S-1200", periodo="2026-03")
    _gen(admin, company, tipo="S-1210", periodo="2026-04")
    out = {}
    for ev in admin.get(f"/api/companies/{company}/esocial/events").json()["eventos"]:
        xml = admin.get(f"/api/companies/{company}/esocial/events/{ev['id']}/xml").text
        out[ev["event_id"]] = xml
    return out


def _retarget(events: dict[str, str], cnpj: str) -> dict[str, str]:
    """Os mesmos eventos como se fossem de outro empregador (CNPJ, raiz e Id do evento, que contém a raiz)."""
    def fix(v: str) -> str:
        return (v.replace(VALID_CNPJ, cnpj).replace(f"<nrInsc>{VALID_CNPJ[:8]}</nrInsc>", f"<nrInsc>{cnpj[:8]}</nrInsc>")
                .replace(f"ID1{VALID_CNPJ[:8]}", f"ID1{cnpj[:8]}"))
    return {fix(i): fix(x) for i, x in events.items()}


class FakeESocial:
    """Serviços de consulta de identificadores e download, respondendo a partir de um conjunto de eventos."""

    def __init__(self, events: dict[str, str]):
        self.events = events
        self.info = {i: D.read_event(x) for i, x in events.items()}
        self.calls = []
        self.windows = []

    def ids_resp(self, ids):
        body = "".join(f"<identificadorEvt><id>{i}</id><nrRec>1.1.{n:019d}</nrRec></identificadorEvt>" for n, i in enumerate(ids, 1))
        return (f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><eSocial xmlns="{RET_ID}">'
                f'<retornoConsultaIdentificadoresEvts><status><cdResposta>200</cdResposta><descResposta>OK</descResposta></status>'
                f'<retornoIdentificadoresEvts><qtdeTotEvtsConsulta>{len(ids)}</qtdeTotEvtsConsulta>'
                + (f"<identificadoresEvts>{body}</identificadoresEvts>" if ids else "") +
                '</retornoIdentificadoresEvts></retornoConsultaIdentificadoresEvts></eSocial></s:Body></s:Envelope>')

    def post(self, url, body, headers, ca_bundle, timeout=120):
        action = headers["SOAPAction"].strip('"').rsplit("/", 1)[1]
        req = body.decode()
        self.calls.append(action)
        assert "<Signature" in req or "ds:Signature" in req
        if action == "ConsultarIdentificadoresEventosTabela":
            tp = re.search(r"<tpEvt>(S-\d{4})</tpEvt>", req).group(1)
            return HttpResult(200, self.ids_resp([i for i, x in self.info.items() if x["tipo"] == tp]))
        if action == "ConsultarIdentificadoresEventosEmpregador":
            tp = re.search(r"<tpEvt>(S-\d{4})</tpEvt>", req).group(1)
            per = re.search(r"<perApur>([\d-]+)</perApur>", req).group(1)
            return HttpResult(200, self.ids_resp([i for i, x in self.info.items() if x["tipo"] == tp and x.get("periodo") == per]))
        if action == "ConsultarIdentificadoresEventosTrabalhador":
            cpf = re.search(r"<cpfTrab>(\d{11})</cpfTrab>", req).group(1)
            self.windows.append(re.search(r"<dtIni>([\d-]{7})", req).group(1))
            # periódicos e não periódicos do trabalhador (manual, seção 7.7.11)
            return HttpResult(200, self.ids_resp([i for i, x in self.info.items() if x.get("cpf") == cpf]))
        if action == "SolicitarDownloadEventosPorId":
            ids = re.findall(r"<id>(ID\d+)</id>", req)
            assert len(ids) <= D.MAX_IDS_DOWNLOAD
            arqs = "".join(
                f'<arquivo><status><cdResposta>201</cdResposta><descResposta>OK</descResposta></status>'
                f'<evt Id="{i}">{self.events[i]}</evt><rec nrRec="1.1.{n:019d}"><eSocial><retornoEvento/></eSocial></rec></arquivo>'
                for n, i in enumerate(ids, 1))
            return HttpResult(200, f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                                   f'<eSocial xmlns="{RET_DL}"><download><status><cdResposta>200</cdResposta>'
                                   f'<descResposta>OK</descResposta></status><retornoSolicDownloadEvts><arquivos>{arqs}</arquivos>'
                                   f'</retornoSolicDownloadEvts></download></eSocial></s:Body></s:Envelope>')
        raise AssertionError(action)


def test_fetch_from_esocial_and_import(admin, company, monkeypatch, clock):
    source = _retarget(_source_events(admin, company), CNPJ_B)
    b = create_company(admin, cnpj=CNPJ_B, razao_social="Empresa B Ltda")
    data, _ = make_pfx(cnpj=CNPJ_B)
    c = upload(admin, data, company_id=b)
    fake = FakeESocial(source)
    monkeypatch.setattr(certs.PfxSigner, "post", fake.post)
    base = f"/api/companies/{b}/esocial"

    r = admin.post(f"{base}/import/fetch", json={"inicio": "2026-01", "fim": "2026-04"})
    assert r.status_code == 422 and "certificado" in r.json()["detail"]  # sem certificado escolhido
    _config(admin, b, cert_id=c["id"], class_trib="", expect=422)
    admin.put(f"/api/companies/{b}", json={"razao_social": "Empresa B Ltda", "cnpj": CNPJ_B, "regime_tributario": "LUCRO_PRESUMIDO"})
    _config(admin, b, cert_id=c["id"])
    r = admin.post(f"{base}/import/fetch", json={"inicio": "2025-12", "fim": "2026-03", "cpfs": ["123"]})
    assert r.status_code == 422  # CPF inválido
    r = admin.post(f"{base}/import/fetch", json={"inicio": "2025-12", "fim": "2026-03"})
    assert r.status_code == 422 and "CPF" in r.json()["detail"] and fake.calls == []  # sem CPF não gasta acesso à toa
    # Sugestões: CPFs que o sistema já conhece (aqui, de um cliente/fornecedor pessoa física)
    admin.post(f"/api/companies/{b}/parties", json={"kind": "FORNECEDOR", "name": "Maria Souza", "document": "529.982.247-25"})
    sug = admin.get(f"{base}/import/cpf-suggestions").json()
    assert [x["cpf"] for x in sug["sugestoes"]] == ["52998224725"] and sug["automaticos"] == 0
    r = admin.post(f"{base}/import/fetch", json={"inicio": "2025-12", "fim": "2026-03", "cpfs": ["52998224725"]})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["situacao"] == "CONCLUIDA", job
    # Só o S-1000 nas tabelas (S-1005/S-1010/S-1020 o eSocial recusa sem a chave de cada item) e o trabalhador mês a mês,
    # do mais recente para o mais antigo (até o mês seguinte ao "até", quando a folha de março é enviada).
    assert fake.calls[0] == "ConsultarIdentificadoresEventosTabela" and fake.calls.count("ConsultarIdentificadoresEventosTabela") == 1
    assert fake.windows == ["2026-04", "2026-03", "2026-02", "2026-01", "2025-12"] and len(fake.calls) <= 10
    assert "SolicitarDownloadEventosPorId" in fake.calls
    tabelas = {i: x.replace("<tpAmb>2</tpAmb>", "<tpAmb>1</tpAmb>") for i, x in source.items()
               if D.read_event(x)["tipo"] in ("S-1005", "S-1010", "S-1020")}  # arquivos exportados da produção
    evs = admin.get(f"{base}/import/events").json()
    assert evs["contagem"].get("BAIXADO") == len(source) - len(tabelas)
    assert all("*****" in (e["resumo"].get("cpf") or "*****") for e in evs["eventos"])  # CPF mascarado no resumo
    # Rubricas, estabelecimento e lotação: pelos arquivos XML do sistema anterior
    r = admin.post(f"{base}/import/files", files=[("files", (f"{i}.xml", (
        f"<arquivo><evt>{x}</evt><retornoEvento><recibo><nrRecibo>1.3.{n:019d}</nrRecibo></recibo></retornoEvento></arquivo>").encode(),
        "text/xml")) for n, (i, x) in enumerate(tabelas.items(), 1)])
    assert r.json()["novos"] == len(tabelas), r.text

    r = admin.post(f"{base}/import/apply")
    assert r.status_code == 200, r.text
    assert r.json()["importados"] == len(source) and not r.json().get("erros"), admin.get(f"{base}/import/events?situacao=ERRO").json()

    emps = admin.get(f"/api/companies/{b}/employees").json()
    assert [x["nome"] for x in emps] == ["Maria Souza"]
    emp = admin.get(f"/api/companies/{b}/employees/{emps[0]['id']}").json()
    assert emp["matricula"] == "A-77" and emp["salario"] == "3300.00" and emp["cbo"] == "252210"
    assert emp["esocial"]["cep"] == "01001000" and emp["esocial"]["sexo"] == "F"
    assert [h["tipo"] for h in emp["historico"]] == ["ADMISSAO", "SALARIO", "AFASTAMENTO", "RETORNO"]
    assert emp["situacao"] == "ATIVO" and len(emp["dependentes"]) == 1
    cfg = admin.get(f"{base}/config").json()
    assert cfg["fpas"] == "515"

    # Nada que já está no eSocial (produção) é gerado de novo para a produção
    _config(admin, b, cert_id=c["id"], environment=1, confirm_production=True)
    assert admin.get(f"{base}/pending").json()["pendentes"] == []
    _gen(admin, b, expect=409, tipo="S-2200", id=emp["id"])
    _gen(admin, b, expect=409, tipo="TABELAS")

    # Folha enviada vira histórico somente leitura, com as descrições das rubricas importadas
    assert admin.get(f"{base}/import/payrolls").json()["periodos"] == ["2026-04", "2026-03"]  # S-1210 do pagamento em abril
    h = admin.get(f"{base}/import/payrolls?periodo=2026-03").json()
    assert h["periodo"] == "2026-03"
    w = h["trabalhadores"][0]
    assert w["nome"] == "Maria Souza" and w["cpf"] == "529.***.***-25"
    itens = {i["codigo"]: i for i in w["demonstrativos"][0]["itens"]}
    assert itens["001"]["descricao"] == "Salário" and itens["OP010"]["descricao"].startswith("Outros proventos")
    assert float(w["proventos"]) > 3000 and float(w["descontos"]) > 0

    # Reimportar não duplica (no dia seguinte: os acessos de hoje já foram usados)
    clock.now += timedelta(days=1)
    r = admin.post(f"{base}/import/fetch", json={"inicio": "2026-03", "fim": "2026-03", "tabelas": False, "trabalhadores": False})
    assert r.json()["situacao"] == "CONCLUIDA"
    assert not admin.post(f"{base}/import/apply").json().get("importados")
    # O XML baixado é prova: não pode ser alterado nem apagado
    with get_engine().connect() as conn:
        for sql in ("update esocial_downloads set xml = 'x'", "delete from esocial_downloads"):
            with pytest.raises(DBAPIError):
                with conn.begin():
                    conn.execute(text(sql))
    jobs = admin.get(f"{base}/import/jobs").json()["buscas"]
    assert len(jobs) == 2 and jobs[0]["registro"]


def _ready_with_cert(admin, company):
    _company_ready(admin, company)
    data, _ = make_pfx()
    c = upload(admin, data, company_id=company)
    _config(admin, company, cert_id=c["id"])
    admin.post(f"/api/companies/{company}/employees", json={
        "registration": "001", "name": "Maria Souza", "cpf": "529.982.247-25", "admission_date": "2025-01-05",
        "birth_date": "1990-04-10", "job_title": "Analista", "cbo": "252210", "salary": "3000.00"})


def test_days_1_to_7_pause_and_resume_automatically(admin, company, monkeypatch, clock):
    _ready_with_cert(admin, company)
    fake = FakeESocial({})
    monkeypatch.setattr(certs.PfxSigner, "post", fake.post)
    clock.now = datetime(2026, 12, 1, 19, 0, tzinfo=imp.BRT)
    job = admin.post(f"/api/companies/{company}/esocial/import/fetch", json={"inicio": "2026-10", "fim": "2026-11"}).json()
    assert job["situacao"] == "PAUSADA" and "dias 1 e 7" in job["progresso"] and "08/12/2026" in job["progresso"]
    assert fake.calls == []  # nenhuma solicitação gasta nos dias bloqueados
    r = admin.post(f"/api/companies/{company}/esocial/import/fetch", json={"inicio": "2026-10", "fim": "2026-11"})
    assert r.status_code == 409  # uma busca por vez
    assert imp.resume_due_jobs() == 0  # ainda não chegou a hora
    clock.now = datetime(2026, 12, 8, 9, 0, tzinfo=imp.BRT)
    assert imp.resume_due_jobs() == 1
    job = admin.get(f"/api/companies/{company}/esocial/import/jobs").json()["buscas"][0]
    assert job["situacao"] == "CONCLUIDA", job
    assert fake.calls == ["ConsultarIdentificadoresEventosTabela"] + ["ConsultarIdentificadoresEventosTrabalhador"] * 3
    assert fake.windows == ["2026-12", "2026-11", "2026-10"]


def test_daily_limit_pauses_until_next_day(admin, company, monkeypatch, clock):
    _ready_with_cert(admin, company)
    fake = FakeESocial({})
    monkeypatch.setattr(certs.PfxSigner, "post", fake.post)
    monkeypatch.setattr(get_settings(), "esocial_download_daily_limit", 3)
    job = admin.post(f"/api/companies/{company}/esocial/import/fetch", json={"inicio": "2026-09", "fim": "2026-11"}).json()
    assert job["situacao"] == "PAUSADA" and "acessos do dia" in job["progresso"] and len(fake.calls) == 3
    assert job["etapas_restantes"] == 2 and fake.windows == ["2026-12", "2026-11"]  # S-1000 e os dois meses mais recentes
    clock.now += timedelta(days=1)
    imp.resume_due_jobs()
    job = admin.get(f"/api/companies/{company}/esocial/import/jobs").json()["buscas"][0]
    assert job["situacao"] == "CONCLUIDA" and len(fake.calls) == 5 and fake.windows[2:] == ["2026-10", "2026-09"]


def test_esocial_limit_answer_pauses_and_job_can_be_cancelled(admin, company, monkeypatch):
    _ready_with_cert(admin, company)

    def limited(self, url, body, headers, ca_bundle, timeout=120):
        return HttpResult(200, f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><eSocial xmlns="{RET_ID}">'
                               '<retornoConsultaIdentificadoresEvts><status><cdResposta>405</cdResposta>'
                               '<descResposta>É possível enviar somente 10 solicitações por dia. Seu limite está esgotado.'
                               '</descResposta></status></retornoConsultaIdentificadoresEvts></eSocial></s:Body></s:Envelope>')

    monkeypatch.setattr(certs.PfxSigner, "post", limited)
    base = f"/api/companies/{company}/esocial/import"
    job = admin.post(f"{base}/fetch", json={"inicio": "2026-01", "fim": "2026-02"}).json()
    assert job["situacao"] == "PAUSADA" and "esgotado" in job["progresso"] and "16/12/2026" in job["progresso"]
    r = admin.post(f"{base}/jobs/{job['id']}/cancel")
    assert r.status_code == 200 and r.json()["situacao"] == "CANCELADA"
    assert admin.post(f"{base}/jobs/{job['id']}/cancel").status_code == 422
    assert admin.post(f"{base}/fetch", json={"inicio": "2026-01", "fim": "2026-02"}).status_code == 202


def test_import_xml_files_from_previous_system(admin, company):
    source = _source_events(admin, company)
    z = create_company(admin, cnpj=CNPJ_C, razao_social="Empresa C Ltda")
    retarget = _retarget(source, CNPJ_C)
    # .zip com um XML por evento (exportação típica de outro sistema), com o recibo junto
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n, (i, x) in enumerate(retarget.items(), 1):
            zf.writestr(f"eventos/{i}.xml", f"<arquivo><evt>{x}</evt><retornoEvento><recibo><nrRecibo>1.2.{n:019d}</nrRecibo>"
                                            f"</recibo></retornoEvento></arquivo>")
    bad = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><eSocial>&e;</eSocial>'
    other = next(iter(source.values())).encode()  # evento de outro empregador
    r = admin.post(f"/api/companies/{z}/esocial/import/files",
                   files=[("files", ("export.zip", buf.getvalue(), "application/zip")), ("files", ("x.xml", bad, "text/xml")),
                          ("files", ("outro.xml", other, "text/xml"))])
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["novos"] == len(retarget) + 1 and any("x.xml" in e for e in res["erros"])
    evs = admin.get(f"/api/companies/{z}/esocial/import/events").json()
    assert evs["contagem"] == {"BAIXADO": len(retarget), "IGNORADO": 1}  # o de outro empregador fica de fora
    assert all(e["recibo"].startswith("1.2.") for e in evs["eventos"] if e["situacao"] == "BAIXADO")
    r = admin.post(f"/api/companies/{z}/esocial/import/files", files=[("files", ("export.zip", buf.getvalue(), "application/zip"))])
    assert r.json()["novos"] == 0  # o mesmo Id não entra duas vezes
    assert admin.post(f"/api/companies/{z}/esocial/import/apply").json()["importados"] == len(retarget)
    assert admin.get(f"/api/companies/{z}/employees").json()[0]["nome"] == "Maria Souza"
    cfg = admin.get(f"/api/companies/{z}/esocial/config").json()  # sindicato e data-base vieram da admissão enviada
    assert cfg["cnpj_sindicato"] == "33000167000101" and cfg["data_base"] == 5


def test_other_employer_events_are_ignored(admin, company):
    source = _source_events(admin, company)
    z = create_company(admin, cnpj=CNPJ_C, razao_social="Empresa C Ltda")
    xml = next(x for x in source.values() if "evtAdmissao" in x).encode()
    r = admin.post(f"/api/companies/{z}/esocial/import/files", files=[("files", ("adm.xml", xml, "text/xml"))])
    assert r.json()["novos"] == 1
    ev = admin.get(f"/api/companies/{z}/esocial/import/events").json()["eventos"][0]
    assert ev["situacao"] == "IGNORADO" and "outro empregador" in ev["mensagem"]
    assert not admin.post(f"/api/companies/{z}/esocial/import/apply").json().get("importados")


def test_recent_months_first_and_download_before_pausing(admin, company, monkeypatch, clock):
    """Com poucos acessos no dia, o que já foi encontrado é baixado antes de pausar: os sócios e funcionários dos meses
    recentes já podem ser importados no mesmo dia."""
    source = _retarget(_source_events(admin, company), CNPJ_B)
    b = create_company(admin, cnpj=CNPJ_B, razao_social="Empresa B Ltda")
    data, _ = make_pfx(cnpj=CNPJ_B)
    c = upload(admin, data, company_id=b)
    admin.put(f"/api/companies/{b}", json={"razao_social": "Empresa B Ltda", "cnpj": CNPJ_B, "regime_tributario": "LUCRO_PRESUMIDO"})
    _config(admin, b, cert_id=c["id"])
    fake = FakeESocial(source)
    monkeypatch.setattr(certs.PfxSigner, "post", fake.post)
    monkeypatch.setattr(get_settings(), "esocial_download_daily_limit", 4)
    base = f"/api/companies/{b}/esocial"
    job = admin.post(f"{base}/import/fetch", json={"inicio": "2026-01", "fim": "2026-11", "cpfs": ["52998224725"]}).json()
    assert job["situacao"] == "PAUSADA", job
    assert fake.calls == ["ConsultarIdentificadoresEventosTabela", "ConsultarIdentificadoresEventosTrabalhador",
                          "ConsultarIdentificadoresEventosTrabalhador", "SolicitarDownloadEventosPorId"]
    assert fake.windows == ["2026-12", "2026-11"]
    assert admin.post(f"{base}/import/apply").json()["importados"] > 0
    assert [x["nome"] for x in admin.get(f"/api/companies/{b}/employees").json()] == ["Maria Souza"]


def test_paused_search_from_old_version_drops_useless_queries(clock):
    p = {"inicio": "2026-10", "fim": "2026-11"}
    old = [{"t": "tabela", "tp": "S-1010"}, {"t": "tabela", "tp": "S-1020"}, {"t": "descobrir", "per": "2026-11"},
           {"t": "cpfs", "ini": "2026-10-01"}, {"t": "trab", "cpf": "52998224725", "n": 1, "de": 1, "ini": "2026-10-01", "janela": "ano"}]
    assert imp._migrate_queue(old, p) == [{"t": "trab", "cpf": "52998224725", "n": 1, "de": 1, "mes": m}
                                          for m in ("2026-12", "2026-11", "2026-10")]
