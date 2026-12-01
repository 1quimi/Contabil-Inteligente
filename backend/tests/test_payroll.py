from datetime import date
from decimal import Decimal

from app.services.payroll_calc import avos_in_year, inss_employee, irrf, notice_days, rest_days, vacation_avos, worked_days_in_month
from tests.conftest import accounts_by_key

D = Decimal

INSS_2026 = {"faixas": [{"ate": "1621.00", "aliquota": "7.5"}, {"ate": "2902.84", "aliquota": "9"},
                        {"ate": "4354.27", "aliquota": "12"}, {"ate": "8475.55", "aliquota": "14"}],
             "teto": "8475.55", "salario_minimo": "1621.00"}
FAIXAS = [{"ate": "2428.80", "aliquota": "0", "deduzir": "0"}, {"ate": "2826.65", "aliquota": "7.5", "deduzir": "182.16"},
          {"ate": "3751.05", "aliquota": "15", "deduzir": "394.16"}, {"ate": "4664.68", "aliquota": "22.5", "deduzir": "675.49"},
          {"ate": None, "aliquota": "27.5", "deduzir": "908.73"}]
IRRF_2025 = {"faixas": FAIXAS, "deducao_dependente": "189.59", "desconto_simplificado": "607.20", "reducao": None}
IRRF_2026 = {**IRRF_2025, "reducao": {"limite_isencao": "5000.00", "reducao_maxima": "312.89", "limite_final": "7350.00",
                                      "constante": "978.62", "fator": "0.133145"}}


# ------------------------------------------------------------------ funções de cálculo

def test_inss_progressive_and_ceiling():
    assert inss_employee(D("1621.00"), INSS_2026)[0] == D("121.58")
    assert inss_employee(D("3000.00"), INSS_2026)[0] == D("248.60")
    assert inss_employee(D("6000.00"), INSS_2026)[0] == D("641.51")
    assert inss_employee(D("8475.55"), INSS_2026)[0] == D("988.09")
    assert inss_employee(D("20000.00"), INSS_2026)[0] == D("988.09")


def test_irrf_table_simplified_discount_and_2026_reduction():
    # R$ 4.000: o desconto simplificado (607,20) supera o INSS (368,60)
    r = irrf(D("4000"), D("368.60"), 0, IRRF_2025)
    assert r["metodo"] == "desconto simplificado" and r["base"] == D("3392.80") and r["valor"] == D("114.76")
    # Em 2026, rendimento até R$ 5.000 fica isento pela redução da Lei 15.270/2025
    r = irrf(D("4000"), D("368.60"), 0, IRRF_2026)
    assert r["imposto_tabela"] == D("114.76") and r["valor"] == D("0.00")
    # R$ 6.000: redução linear 978,62 - 0,133145 x 6.000 = 179,75
    r = irrf(D("6000"), D("641.51"), 0, IRRF_2026)
    assert r["base"] == D("5358.49") and r["imposto_tabela"] == D("564.85") and r["reducao"] == D("179.75") and r["valor"] == D("385.10")
    # Acima de R$ 7.350 não há redução
    r = irrf(D("8000"), D("921.51"), 0, IRRF_2026)
    assert r["reducao"] == 0 and r["valor"] == D("1037.85")
    # Dependentes
    r = irrf(D("8000"), D("921.51"), 2, IRRF_2026)
    assert r["base"] == D("6699.31")


def test_dates_and_proportions():
    assert worked_days_in_month(date(2026, 3, 1), date(2026, 3, 10)) == 21
    assert worked_days_in_month(date(2026, 2, 1), date(2020, 1, 1)) == 30
    assert worked_days_in_month(date(2026, 3, 1), date(2020, 1, 1), date(2026, 3, 20)) == 20
    assert rest_days(date(2026, 3, 1)) == (26, 5)
    assert avos_in_year(2026, date(2026, 3, 17), date(2026, 12, 31)) == 10  # março: 15 dias
    assert avos_in_year(2026, date(2026, 3, 18), date(2026, 12, 31)) == 9
    assert notice_days(date(2020, 5, 1), date(2026, 4, 30)) == 45
    assert notice_days(date(2000, 1, 1), date(2026, 1, 1)) == 90
    assert vacation_avos(date(2026, 3, 1), date(2026, 4, 25)) == 2


# ------------------------------------------------------------------ API

def _setup(admin, company, configure=True):
    if configure:
        r = admin.put(f"/api/companies/{company}/payroll-settings",
                      json={"employer_inss_pct": "20", "rat_pct": "2", "fap": "1", "third_parties_pct": "5.8", "fgts_pct": "8"})
        assert r.status_code == 200, r.text


def _emp(admin, company, expect=201, **kw):
    body = {"registration": "001", "name": "Maria Souza", "cpf": "529.982.247-25", "admission_date": "2025-01-05",
            "job_title": "Analista", "salary": "3000.00", **kw}
    r = admin.post(f"/api/companies/{company}/employees", json=body)
    assert r.status_code == expect, r.text
    return r.json()


def _run(admin, company, expect=201, **kw):
    r = admin.post(f"/api/companies/{company}/payroll-runs", json=kw)
    assert r.status_code == expect, r.text
    return r.json()


def _items(slip):
    return {i["codigo"]: D(i["valor"]) for i in slip["rubricas"]}


def test_employee_registry_history_and_masking(admin, company):
    e = _emp(admin, company)
    assert e["cpf"] == "***.982.247-**"
    _emp(admin, company, expect=409, registration="002")  # CPF repetido
    _emp(admin, company, expect=422, registration="003", cpf="111.111.111-11")
    _emp(admin, company, expect=422, registration="004", cpf="390.533.447-05", pis="12345678901")
    r = admin.post(f"/api/companies/{company}/employees/{e['id']}/contract-changes",
                   json={"date": "2026-02-01", "salary": "3300", "reason": "Reajuste anual"})
    assert r.status_code == 200 and r.json()["salario"] == "3300.00"
    r = admin.post(f"/api/companies/{company}/employees/{e['id']}/dependents",
                   json={"name": "João Souza", "relation": "FILHO", "birth_date": "2015-05-01"})
    assert r.status_code == 201
    d = admin.get(f"/api/companies/{company}/employees/{e['id']}").json()
    assert [h["tipo"] for h in d["historico"]] == ["ADMISSAO", "SALARIO"]
    assert len(d["dependentes"]) == 1
    # O CPF nunca é gravado em claro
    from sqlalchemy import text
    from app.db import get_engine
    with get_engine().connect() as c:
        raw = c.execute(text("select cpf from employees")).scalar()
        assert "52998224725" not in raw
        c.rollback()
        import pytest
        from sqlalchemy.exc import DBAPIError
        with pytest.raises(DBAPIError):
            with c.begin():
                c.execute(text("update employee_events set description = 'x'"))


def test_monthly_payroll_with_overtime_and_accounting(admin, company):
    _setup(admin, company)
    k = accounts_by_key(admin, company)
    e = _emp(admin, company)
    socio = _emp(admin, company, registration="900", name="Carlos Sócio", cpf="390.533.447-05", kind="SOCIO",
                 job_title="Sócio administrador", salary="5000", admission_date="2020-01-01")
    run = _run(admin, company, kind="MENSAL", competence="2026-03-01", payment_date="2026-04-05")
    _run(admin, company, expect=409, kind="MENSAL", competence="2026-03-01", payment_date="2026-04-05")
    r = admin.put(f"/api/companies/{company}/payroll-runs/{run['id']}/payslips/{e['id']}",
                  json={"inputs": {"horas_extras_50": "10", "faltas_dias": "1", "vale_transporte_custo": "300"}})
    assert r.status_code == 200, r.text
    slips = {s["funcionario"]["id"]: s for s in r.json()["recibos"]}
    it = _items(slips[e["id"]])
    assert it["001"] == D("3000.00")
    assert it["002"] == D("204.55")  # 3000/220 x 1,5 x 10
    assert it["004"] == D("39.34")  # DSR: 204,55 / 26 úteis x 5 domingos
    assert it["501"] == D("100.00")
    base = D("3000") + D("204.55") + D("39.34") - D("100")
    assert D(slips[e["id"]]["bases"]["base_inss"]) == base
    assert it["601"] == inss_employee(base, INSS_2026)[0]
    assert it["503"] == D("180.00")  # 6% do salário, limitado ao custo do VT
    assert D(slips[e["id"]]["bases"]["fgts"]) == (base * D("0.08")).quantize(D("0.01"))
    assert D(slips[e["id"]]["bases"]["inss_patronal"]) == (base * D("0.278")).quantize(D("0.01"))
    s_it = _items(slips[socio["id"]])
    assert s_it["010"] == D("5000.00") and s_it["601"] == D("550.00")  # 11%
    assert D(slips[socio["id"]]["bases"]["inss_patronal"]) == D("1000.00")  # 20%, sem RAT/terceiros
    assert "fgts" not in slips[socio["id"]]["bases"] or D(slips[socio["id"]]["bases"]["fgts"]) == 0

    r = admin.post(f"/api/companies/{company}/payroll-runs/{run['id']}/close")
    assert r.status_code == 200, r.text
    closed = r.json()
    assert closed["situacao"] == "FECHADA" and closed["lancamento"]
    tb = {l["codigo"]: l for l in admin.get(f"/api/companies/{company}/reports/trial-balance?start=2026-03-01&end=2026-03-31").json()["linhas"]}
    t = closed["totais"]
    sal_net = D(slips[e["id"]]["liquido"])
    assert D(tb["2.1.2.01"]["creditos"]) == sal_net
    assert D(tb["2.1.2.02"]["creditos"]) == D(slips[socio["id"]]["liquido"])
    assert D(tb["2.1.2.03"]["creditos"]) == D(t["inss_empregados"]) + D(t["inss_patronal"])
    assert D(tb["2.1.2.04"]["creditos"]) == D(t["fgts"])
    assert D(tb["4.2.1.02"]["debitos"]) == D("5000.00")
    # Fechado não aceita alterações; reabrir estorna o lançamento
    r = admin.put(f"/api/companies/{company}/payroll-runs/{run['id']}/payslips/{e['id']}", json={"inputs": {}})
    assert r.status_code == 409
    r = admin.post(f"/api/companies/{company}/payroll-runs/{run['id']}/reopen", json={"reason": "Horas extras lançadas a maior"})
    assert r.status_code == 200 and r.json()["situacao"] == "RASCUNHO"
    tb = {l["codigo"]: l for l in admin.get(f"/api/companies/{company}/reports/trial-balance?start=2026-03-01&end=2026-03-31").json()["linhas"]}
    assert D(tb["2.1.2.01"]["saldo_atual"]["valor"]) == 0
    # Rascunho que já foi fechado não pode ser descartado
    assert admin.delete(f"/api/companies/{company}/payroll-runs/{run['id']}").status_code == 409
    pdf = admin.get(f"/api/companies/{company}/payroll-runs/{run['id']}/payslips.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_vacation_reduces_monthly_salary_and_shares_inss(admin, company):
    _setup(admin, company)
    e = _emp(admin, company)
    _run(admin, company, expect=422, kind="FERIAS", payment_date="2026-02-26",
         params={"employee_id": e["id"], "inicio": "2025-12-01", "dias": 30})  # período aquisitivo incompleto
    v = _run(admin, company, kind="FERIAS", payment_date="2026-02-26", params={"employee_id": e["id"], "inicio": "2026-03-02", "dias": 20,
                                                                              "abono_dias": 10})
    it = _items(v["recibos"][0])
    assert it["101"] == D("2000.00") and it["102"] == D("666.67") and it["103"] == D("1000.00") and it["104"] == D("333.33")
    assert it["601"] == inss_employee(D("2666.67"), INSS_2026)[0]  # abono não incide
    assert admin.post(f"/api/companies/{company}/payroll-runs/{v['id']}/close").status_code == 200
    m = _run(admin, company, kind="MENSAL", competence="2026-03-01", payment_date="2026-04-05")
    it = _items(m["recibos"][0])
    assert it["001"] == D("1000.00")  # 30 - 20 dias de férias
    total_inss = inss_employee(D("1000") + D("2666.67"), INSS_2026)[0]
    assert it["601"] == total_inss - inss_employee(D("2666.67"), INSS_2026)[0]
    emp = admin.get(f"/api/companies/{company}/employees/{e['id']}").json()
    assert emp["ferias"]["dias_concedidos"] == 30


def test_thirteenth_salary_installments(admin, company):
    _setup(admin, company, configure=False)
    e = _emp(admin, company, admission_date="2026-03-10", salary="2400")
    _run(admin, company, expect=422, kind="DECIMO_PRIMEIRA", competence="2026-12-01", payment_date="2026-12-10")
    p1 = _run(admin, company, kind="DECIMO_PRIMEIRA", competence="2026-11-01", payment_date="2026-11-30")
    assert _items(p1["recibos"][0])["201"] == D("900.00")  # 2400/12 x 9 avos x 50%
    assert admin.post(f"/api/companies/{company}/payroll-runs/{p1['id']}/close").status_code == 200
    p2 = _run(admin, company, kind="DECIMO_SEGUNDA", competence="2026-12-01", payment_date="2026-12-18")
    s = p2["recibos"][0]
    it = _items(s)
    assert it["202"] == D("2000.00") and it["203"] == D("900.00")
    assert it["601"] == inss_employee(D("2000"), INSS_2026)[0]
    assert D(s["liquido"]) == D("2000") - D("900") - it["601"] - it.get("602", 0)
    assert admin.post(f"/api/companies/{company}/payroll-runs/{p2['id']}/close").status_code == 200
    k = accounts_by_key(admin, company)
    tb = {l["codigo"]: l for l in admin.get(f"/api/companies/{company}/reports/trial-balance?start=2026-11-01&end=2026-12-31").json()["linhas"]}
    assert D(tb["4.2.1.06"]["saldo_atual"]["valor"]) == D("2000.00")  # despesa total = 13º integral
    assert D(tb["2.1.2.07"]["creditos"]) == D("900.00") + D(s["liquido"])


def test_termination_without_cause(admin, company):
    _setup(admin, company)
    e = _emp(admin, company, admission_date="2024-03-01")
    r = _run(admin, company, kind="RESCISAO", payment_date="2026-03-30",
             params={"employee_id": e["id"], "data_desligamento": "2026-03-20", "tipo": "SEM_JUSTA_CAUSA", "aviso": "INDENIZADO"})
    r = admin.put(f"/api/companies/{company}/payroll-runs/{r['id']}/payslips/{e['id']}", json={"inputs": {"saldo_fgts": "5000"}}).json()
    s = r["recibos"][0]
    it = _items(s)
    assert it["301"] == D("2000.00")  # 20 dias
    assert it["302"] == D("3600.00")  # 36 dias de aviso (30 + 3 x 2 anos)
    assert it["303"] == D("1000.00")  # 4/12 com projeção do aviso até 25/04
    assert it["309"] == D("6000.00") and it["310"] == D("2000.00")  # 1º período: concessivo vencido -> em dobro
    assert it["305"] == D("3000.00") and it["306"] == D("1000.00")  # 2º período: simples
    assert it["307"] == D("500.00") and it["308"] == D("166.67")  # 2/12 proporcionais
    assert it["601"] == D("155.69") and it["603"] == D("75.00")
    assert D(s["bases"]["fgts"]) == D("528.00")  # 8% de (2.000 + 3.600 + 1.000)
    assert it["901"] == D("2211.20")  # 40% de (5.000 + 528)
    assert admin.post(f"/api/companies/{company}/payroll-runs/{r['id']}/close").status_code == 200
    emp = admin.get(f"/api/companies/{company}/employees/{e['id']}").json()
    assert emp["situacao"] == "DESLIGADO" and emp["desligamento"] == "2026-03-20"
    # Desligado não entra na folha mensal da competência
    _run(admin, company, expect=422, kind="MENSAL", competence="2026-03-01", payment_date="2026-04-05")


def test_tax_tables_and_permissions(admin, company):
    tables = admin.get("/api/tax-tables").json()
    assert {(t["tipo"], t["vigencia"]) for t in tables} >= {("INSS", "2026-01-01"), ("IRRF", "2026-01-01")}
    assert all(t["fonte"] for t in tables)
    bad = admin.post("/api/tax-tables", json={"kind": "INSS", "valid_from": "2027-01-01", "source": "Portaria teste",
                                              "data": {"faixas": [{"ate": "2000", "aliquota": "7.5"}, {"ate": "1000", "aliquota": "9"}],
                                                       "teto": "9000", "salario_minimo": "1700"}})
    assert bad.status_code == 422
    _emp(admin, company, admission_date="2023-01-05")
    r = admin.post(f"/api/companies/{company}/payroll-runs", json={"kind": "MENSAL", "competence": "2024-06-01", "payment_date": "2024-07-05"})
    assert r.status_code == 422 and r.json()["code"] == "tabela_ausente", r.text
    from tests.test_auth_security import _user
    uid, cli = _user(admin, "fin@empresa.com", "AUXILIAR")
    admin.put(f"/api/users/{uid}/access", json=[{"company_id": company, "role": "AUXILIAR"}])
    assert cli.get(f"/api/companies/{company}/employees").status_code == 403
    admin.put(f"/api/users/{uid}/access", json=[{"company_id": company, "role": "DP"}])
    assert cli.get(f"/api/companies/{company}/employees").status_code == 200


def test_discard_draft_and_dependent_cpf_kept(admin, company):
    _setup(admin, company)
    e = _emp(admin, company)
    run = _run(admin, company, kind="MENSAL", competence="2026-03-01", payment_date="2026-04-05")
    assert admin.delete(f"/api/companies/{company}/payroll-runs/{run['id']}").status_code == 200
    assert admin.get(f"/api/companies/{company}/payroll-runs/{run['id']}").status_code == 404
    url = f"/api/companies/{company}/employees/{e['id']}/dependents"
    dep = admin.post(url, json={"name": "Ana Souza", "relation": "FILHO", "cpf": "390.533.447-05"}).json()
    assert admin.put(f"{url}/{dep['id']}", json={"name": "Ana Lima Souza", "relation": "FILHO"}).status_code == 200
    d = admin.get(f"/api/companies/{company}/employees/{e['id']}").json()["dependentes"][0]
    assert d["nome"] == "Ana Lima Souza" and d["cpf"] == "***.533.447-**"
    # aviso prévio inválido na rescisão
    _run(admin, company, expect=422, kind="RESCISAO", payment_date="2026-03-30",
         params={"employee_id": e["id"], "data_desligamento": "2026-03-20", "tipo": "SEM_JUSTA_CAUSA", "aviso": "X"})
