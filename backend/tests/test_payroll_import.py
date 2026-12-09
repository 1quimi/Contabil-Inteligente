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


OTHER_CPF = "11144477735"  # sócio que não está cadastrado em nenhuma empresa do escritório


def _partner_payroll_like_user(source: dict[str, str], cnpj: str, cpf: str = OTHER_CPF) -> dict[str, str]:
    """Só o S-1200 do sócio, como o usuário importou: sem nome (quem tem S-2300 enviado não tem infoComplem) e com
    rubricas da tabela do sistema anterior, cujo S-1010 não foi importado."""
    import re
    out = {}
    for i, x in _retarget(source, cnpj).items():
        if "evtRemun" in x and "39053344705" in x:
            x = re.sub(r"<infoComplem>.*?</infoComplem>", "", x, flags=re.S)
            x = re.sub(r"<ideTabRubr>[^<]*</ideTabRubr>", "<ideTabRubr>ANTIGA</ideTabRubr>", x)
            out[i] = x.replace("<cpfTrab>39053344705</cpfTrab>", f"<cpfTrab>{cpf}</cpfTrab>")
    assert len(out) == 1 and "nmTrab" not in next(iter(out.values()))
    return out


def test_partner_without_name_in_payroll_found_by_cpf_in_office_statement(admin, company):
    """Caso do usuário: S-1200 de sócio sem nome e sem as rubricas cadastradas. O nome vem do extrato de outra empresa do
    escritório ("NOME - CPF" no histórico) e o pró-labore é estimado pela maior rubrica, avisando."""
    from tests.conftest import ofx
    source, _ = _source(admin, company)
    c = f"/api/companies/{company}"
    admin.post(f"{c}/bank-accounts", json={"bank_code": "341", "agency": "1234", "account_number": "567890"})
    data = ofx("itau_sgml.ofx").replace(b"PIX RECEBIDO CLIENTE ALFA SERVICOS",
                                        b"Transf Pix enviada - JOAO SOCIO DA SILVA - 111.444.777-35")
    assert admin.post(f"{c}/ofx-imports", files={"file": ("x.ofx", data)}).status_code in (200, 201)
    z = create_company(admin, cnpj=CNPJ_C, razao_social="Empresa C Ltda")
    _upload(admin, z, _partner_payroll_like_user(source, CNPJ_C))
    res = admin.post(f"/api/companies/{z}/esocial/import/apply").json()
    assert res["cadastros"]["socios_cadastrados"] == 1 and not res["cadastros"]["sem_nome"]
    emps = admin.get(f"/api/companies/{z}/employees").json()
    assert [e["nome"] for e in emps] == ["JOAO SOCIO DA SILVA"]
    socio = admin.get(f"/api/companies/{z}/employees/{emps[0]['id']}").json()
    assert socio["tipo"] == "SOCIO" and Decimal(socio["salario"]) == Decimal("5000")
    assert "extrato bancário" in socio["observacoes"] and "estimado pela maior rubrica" in socio["observacoes"]
    w = admin.get(f"/api/companies/{z}/esocial/import/payrolls").json()["trabalhadores"][0]
    assert w["funcionario_id"] == emps[0]["id"] and w["categoria"] == "723"
    assert Decimal(w["proventos"]) == 0 and Decimal(w["sem_classificacao"]) > 5000


def test_partner_without_name_anywhere_is_registered_with_typed_name(admin, company):
    source, _ = _source(admin, company)
    z = create_company(admin, cnpj=CNPJ_C, razao_social="Empresa C Ltda")
    _upload(admin, z, _partner_payroll_like_user(source, CNPJ_C))
    res = admin.post(f"/api/companies/{z}/esocial/import/apply").json()["cadastros"]
    assert res["socios_cadastrados"] == 0 and admin.get(f"/api/companies/{z}/employees").json() == []
    assert [(s["cpf"], s["cpf_mascarado"], Decimal(s["pro_labore"])) for s in res["sem_nome"]] == \
        [(OTHER_CPF, "111.***.***-35", Decimal("5000"))]
    assert any("111.***.***-35" in a and "nome" in a for a in res["avisos"])
    r = admin.post(f"/api/companies/{z}/esocial/import/registrations", json={"nomes": {"111.444.777-35": "João Sócio"}})
    assert r.status_code == 200 and r.json()["socios_cadastrados"] == 1 and not r.json()["sem_nome"]
    emp = admin.get(f"/api/companies/{z}/employees").json()
    assert [e["nome"] for e in emp] == ["João Sócio"]


def test_partner_without_name_takes_registration_from_another_office_company(admin, company):
    source, _ = _source(admin, company)
    z = create_company(admin, cnpj=CNPJ_C, razao_social="Empresa C Ltda")
    _upload(admin, z, _partner_payroll_like_user(source, CNPJ_C, cpf="39053344705"))
    res = admin.post(f"/api/companies/{z}/esocial/import/apply").json()["cadastros"]
    assert res["socios_cadastrados"] == 1
    emp = admin.get(f"/api/companies/{z}/employees").json()[0]
    socio = admin.get(f"/api/companies/{z}/employees/{emp['id']}").json()
    assert socio["nome"] == "Carlos Sócio" and socio["nascimento"] == "1980-02-03" and "cadastro na empresa" in socio["observacoes"]
