"""Aproveitamento da folha importada do eSocial: cadastros de sócios e empregados e repetição da folha anterior.

As folhas "do sistema anterior" são geradas pelo próprio sistema numa empresa de origem (XML no leiaute oficial) e
importadas como arquivos em outra empresa.
"""
import io
import zipfile
from decimal import Decimal

from tests.conftest import create_company
from tests.test_esocial import ESOCIAL_DATA, _company_ready, _config, _employee, _gen
from tests.test_esocial_import import CNPJ_C, _retarget

MARCH_INPUTS = {"horas_extras_50": "10", "faltas_dias": "1", "vale_transporte_custo": "300", "adiantamento": "500",
                "outros_proventos": [{"descricao": "Prêmio", "valor": "200", "inss": False, "irrf": True, "fgts": False}],
                "outros_descontos": [{"descricao": "Convênio farmácia", "valor": "45.90"}]}


def _source(admin, company, with_admission=True) -> tuple[dict[str, str], dict]:
    _company_ready(admin, company)
    _config(admin, company)
    _gen(admin, company, tipo="TABELAS")
    e = _employee(admin, company, registration="A-77")
    admin.put(f"/api/companies/{company}/employees/{e['id']}/esocial", json=ESOCIAL_DATA)
    if with_admission:
        _gen(admin, company, tipo="S-2200", id=e["id"])
    s = _employee(admin, company, registration="S-1", name="Carlos Sócio", cpf="390.533.447-05", kind="SOCIO",
                  job_title="Sócio administrador", salary="5000", birth_date="1980-02-03", cbo="121010")
    run = admin.post(f"/api/companies/{company}/payroll-runs",
                     json={"kind": "MENSAL", "competence": "2026-03-01", "payment_date": "2026-04-05"}).json()
    r = admin.put(f"/api/companies/{company}/payroll-runs/{run['id']}/payslips/{e['id']}", json={"inputs": MARCH_INPUTS})
    assert r.status_code == 200, r.text
    assert admin.post(f"/api/companies/{company}/payroll-runs/{run['id']}/close").status_code == 200
    _gen(admin, company, tipo="S-1200", periodo="2026-03")
    out = {}
    for ev in admin.get(f"/api/companies/{company}/esocial/events").json()["eventos"]:
        out[ev["event_id"]] = admin.get(f"/api/companies/{company}/esocial/events/{ev['id']}/xml").text
    return out, {"empregado": e, "socio": s, "run": run}


def _upload(admin, cid, events: dict[str, str]):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n, (i, x) in enumerate(events.items(), 1):
            zf.writestr(f"{i}.xml", f"<arquivo><evt>{x}</evt><retornoEvento><recibo><nrRecibo>1.2.{n:019d}</nrRecibo>"
                                    f"</recibo></retornoEvento></arquivo>")
    r = admin.post(f"/api/companies/{cid}/esocial/import/files", files=[("files", ("export.zip", buf.getvalue(), "application/zip"))])
    assert r.status_code == 200, r.text


def _slip(admin, cid, run_id, name):
    run = admin.get(f"/api/companies/{cid}/payroll-runs/{run_id}").json()
    return run, next(s for s in run["recibos"] if s["funcionario"]["nome"] == name)


def test_partner_is_registered_and_previous_payroll_is_replicated(admin, company):
    source, src = _source(admin, company)
    assert "<qtdRubr>10.00</qtdRubr>" in next(x for x in source.values() if "evtRemun" in x)  # horas extras com a quantidade
    z = create_company(admin, cnpj=CNPJ_C, razao_social="Empresa C Ltda")
    _upload(admin, z, _retarget(source, CNPJ_C))
    res = admin.post(f"/api/companies/{z}/esocial/import/apply").json()
    assert res["importados"] > 0 and not res.get("erros")
    assert res["cadastros"]["socios_cadastrados"] == 1

    emps = {e["nome"]: e for e in admin.get(f"/api/companies/{z}/employees").json()}
    assert set(emps) == {"Maria Souza", "Carlos Sócio"}
    socio = admin.get(f"/api/companies/{z}/employees/{emps['Carlos Sócio']['id']}").json()
    assert socio["tipo"] == "SOCIO" and Decimal(socio["salario"]) == Decimal("5000")
    assert socio["nascimento"] == "1980-02-03" and socio["admissao"] == "2026-03-01" and "estimado" in socio["observacoes"]
    # o sócio não vira pendência de admissão (S-2200) e a folha importada passa a constar no cadastro dele
    pend = admin.get(f"/api/companies/{z}/esocial/pending").json()["pendentes"]
    assert not [p for p in pend if p["tipo"] == "S-2200"]
    hist = admin.get(f"/api/companies/{z}/esocial/import/payrolls").json()
    assert {w["funcionario_id"] for w in hist["trabalhadores"]} == {emps["Maria Souza"]["id"], emps["Carlos Sócio"]["id"]}
    # rodar de novo não duplica
    again = admin.post(f"/api/companies/{z}/esocial/import/registrations").json()
    assert again["socios_cadastrados"] == 0 and again["cadastros_completados"] == 0

    admin.put(f"/api/companies/{z}/payroll-settings",
              json={"employer_inss_pct": "20", "rat_pct": "2", "fap": "1", "third_parties_pct": "5.8", "fgts_pct": "8"})
    r = admin.post(f"/api/companies/{z}/payroll-runs", json={"kind": "MENSAL", "competence": "2026-04-01",
                                                              "payment_date": "2026-05-05", "params": {"replicar": True}})
    assert r.status_code == 201, r.text
    run, maria = _slip(admin, z, r.json()["id"], "Maria Souza")
    rep = run["parametros"]["replicada"]
    assert rep["origem"] == "ESOCIAL" and rep["competencia"] == "2026-03" and rep["funcionarios"] == 2
    inp = maria["lancamentos"]
    assert Decimal(inp["horas_extras_50"]) == 10 and Decimal(inp["faltas_dias"]) == 1
    assert Decimal(inp["adiantamento"]) == 500 and Decimal(inp["vale_transporte_custo"]) == Decimal("180.00")  # 6% de 3.000
    assert inp["outros_proventos"] == [{"descricao": "Outros proventos (INSS não, IRRF sim, FGTS não)", "valor": "200.00",
                                        "inss": False, "irrf": True, "fgts": False}]
    assert inp["outros_descontos"] == [{"descricao": "Outros descontos", "valor": "45.90"}]
    codes = {i["codigo"]: Decimal(i["valor"]) for i in maria["rubricas"]}
    assert codes["002"] > 0 and codes["501"] == Decimal("100.00") and codes["504"] == 500
    _, socio_slip = _slip(admin, z, r.json()["id"], "Carlos Sócio")
    assert {i["codigo"] for i in socio_slip["rubricas"]} >= {"010", "601"} and not socio_slip["lancamentos"]


def test_replicate_from_system_run_and_without_previous(admin, company):
    source, src = _source(admin, company)
    r = admin.post(f"/api/companies/{company}/payroll-runs", json={"kind": "MENSAL", "competence": "2026-04-01",
                                                                    "payment_date": "2026-05-05", "params": {"replicar": True}})
    run, maria = _slip(admin, company, r.json()["id"], "Maria Souza")
    assert run["parametros"]["replicada"]["origem"] == "SISTEMA"
    assert maria["lancamentos"] == MARCH_INPUTS
    # sem a opção, começa em branco; sem folha anterior, avisa
    r = admin.post(f"/api/companies/{company}/payroll-runs", json={"kind": "MENSAL", "competence": "2026-05-01",
                                                                    "payment_date": "2026-06-05"})
    assert all(not s["lancamentos"] for s in admin.get(f"/api/companies/{company}/payroll-runs/{r.json()['id']}").json()["recibos"])
    r = admin.post(f"/api/companies/{company}/payroll-runs", json={"kind": "MENSAL", "competence": "2026-02-01",
                                                                    "payment_date": "2026-03-05", "params": {"replicar": True}})
    assert r.json()["parametros"]["replicada"]["funcionarios"] == 0


def test_employee_without_admission_is_reported_not_invented(admin, company):
    source, _ = _source(admin, company, with_admission=False)
    z = create_company(admin, cnpj=CNPJ_C, razao_social="Empresa C Ltda")
    _upload(admin, z, _retarget(source, CNPJ_C))
    res = admin.post(f"/api/companies/{z}/esocial/import/apply").json()
    assert res["cadastros"]["faltam_admissoes"] == 1
    assert any("529.***.***-25" in a and "S-2200" in a for a in res["cadastros"]["avisos"])
    assert [e["nome"] for e in admin.get(f"/api/companies/{z}/employees").json()] == ["Carlos Sócio"]
