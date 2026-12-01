import csv
import io
from decimal import Decimal

from openpyxl import load_workbook

from tests.conftest import accounts_by_code, accounts_by_key, post_entry

D = Decimal


def _scenario(admin, company):
    k = accounts_by_key(admin, company)
    c = accounts_by_code(admin, company)
    a = admin.post(f"/api/companies/{company}/bank-accounts", json={"bank_code": "341", "agency": "1234", "account_number": "567890"}).json()
    b = admin.post(f"/api/companies/{company}/bank-accounts", json={"bank_code": "001", "agency": "0001", "account_number": "11111"}).json()
    ba, bb = a["conta_contabil"]["id"], b["conta_contabil"]["id"]
    E = lambda d, h, dr, cr, v: post_entry(admin, company, d, h, [{"account_id": dr, "debit": v}, {"account_id": cr, "credit": v}])
    E("2025-01-02", "Integralização de capital", ba, k["capital_social"]["id"], "10000")
    E("2025-02-01", "Empréstimo capital de giro", ba, k["emprestimos_cp"]["id"], "5000")
    E("2025-03-01", "Compra de computadores", c["1.2.3.03"]["id"], ba, "2000")
    E("2025-04-01", "Serviços prestados", ba, k["receita_servicos"]["id"], "3000")
    E("2025-04-15", "Energia elétrica", k["despesa_energia"]["id"], ba, "800")
    E("2025-05-01", "Transferência entre contas", bb, ba, "1500")
    E("2025-06-01", "Serviço a prazo", k["clientes"]["id"], k["receita_servicos"]["id"], "700")  # sem caixa
    return k, c, ba, bb


def test_dfc_direct_method(admin, company):
    _scenario(admin, company)
    d = admin.get(f"/api/companies/{company}/reports/cash-flow-statement?start=2025-01-01&end=2025-12-31").json()
    assert d["confere"] is True
    acts = {a["atividade"]: a for a in d["atividades"]}
    assert D(acts["OPERACIONAL"]["total"]) == D("2200.00")
    assert D(acts["INVESTIMENTO"]["total"]) == D("-2000.00")
    assert D(acts["FINANCIAMENTO"]["total"]) == D("15000.00")
    assert D(d["variacao_liquida"]) == D("15200.00") == D(d["saldo_final"])
    # Transferência entre contas próprias não aparece
    assert all("Transfer" not in l["descricao"] for a in d["atividades"] for l in a["linhas"])
    r = admin.get(f"/api/companies/{company}/reports/cash-flow-statement?start=2025-12-31&end=2025-01-01")
    assert r.status_code == 422


def test_dmpl_and_dlpa_follow_closing_and_distribution(admin, company):
    k, c, ba, _ = _scenario(admin, company)
    assert admin.post(f"/api/companies/{company}/fiscal-years/2025/close").status_code == 200
    d = admin.get(f"/api/companies/{company}/reports/equity-statement?start=2025-01-01&end=2025-12-31").json()
    assert d["confere"] is True
    rows = {m["descricao"]: m for m in d["movimentos"]}
    cols = {col["nome"]: col["id"] for col in d["colunas"]}
    capital_col = next(v for n, v in cols.items() if "CAPITAL" in n.upper())
    assert D(rows["Integralização e aumento de capital / aportes"]["valores"][capital_col]) == D("10000.00")
    assert D(rows["Resultado líquido do período"]["total"]) == D("2900.00")
    assert D(d["saldo_final"]["total"]) == D("12900.00")

    # 2026: distribuição de lucros e constituição de reserva
    post_entry(admin, company, "2026-02-01", "Distribuição de lucros", [
        {"account_id": k["lucros_acumulados"]["id"], "debit": "1000"}, {"account_id": k["lucros_distribuir"]["id"], "credit": "1000"}])
    post_entry(admin, company, "2026-02-02", "Reserva legal", [
        {"account_id": k["lucros_acumulados"]["id"], "debit": "145"}, {"account_id": c["2.3.2.01"]["id"], "credit": "145"}])
    d = admin.get(f"/api/companies/{company}/reports/equity-statement?start=2026-01-01&end=2026-12-31").json()
    assert d["confere"] is True
    labels = [m["descricao"] for m in d["movimentos"]]
    assert "Distribuição de lucros e devoluções aos sócios" in labels
    assert "Constituição de reservas e transferências entre contas do PL" in labels

    dl = admin.get(f"/api/companies/{company}/reports/retained-earnings?start=2026-01-01&end=2026-12-31").json()
    assert D(dl["saldo_inicial"]) == D("2900.00")
    assert D(dl["saldo_final"]) == D("1755.00")
    assert sum(D(m["valor"]) for m in dl["movimentos"]) == D("-1145.00")


def test_notes_are_written_by_user_and_audited(admin, company):
    n = admin.get(f"/api/companies/{company}/reports/notes/2025").json()
    assert n["salvo"] is False and n["secoes"] and all(s["texto"] == "" for s in n["secoes"])
    # Sem texto redigido não há o que exportar
    assert admin.get(f"/api/companies/{company}/reports/export/notes?year=2025&format=pdf").status_code == 422
    secs = [{"titulo": "Contexto operacional", "texto": "A empresa presta serviços de consultoria."}]
    r = admin.put(f"/api/companies/{company}/reports/notes/2025", json={"secoes": secs})
    assert r.status_code == 200 and r.json()["salvo"] is True
    r = admin.get(f"/api/companies/{company}/reports/export/notes?year=2025&format=csv")
    assert r.status_code == 200 and "consultoria" in r.content.decode("utf-8-sig")
    actions = [a["acao"] for a in admin.get("/api/audit").json()]
    assert "notas.salvar" in actions


def test_exports_in_all_formats(admin, company):
    k, c, ba, _ = _scenario(admin, company)
    base = f"/api/companies/{company}/reports/export"
    q = "start=2025-01-01&end=2025-12-31"
    for name, params in [("trial-balance", q), ("balance-sheet", "at=2025-12-31"), ("income-statement", q), ("journal", q),
                         ("ledger", f"{q}&account_id={ba}"), ("cash-flow-statement", q), ("equity-statement", q),
                         ("retained-earnings", q)]:
        for fmt, magic in (("pdf", b"%PDF"), ("xlsx", b"PK"), ("csv", None)):
            r = admin.get(f"{base}/{name}?{params}&format={fmt}")
            assert r.status_code == 200, (name, fmt, r.text)
            assert "attachment" in r.headers["content-disposition"]
            if magic:
                assert r.content.startswith(magic), (name, fmt)
    # Conteúdo do CSV e do XLSX da DRE
    r = admin.get(f"{base}/income-statement?{q}&format=csv")
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    assert any("2.900,00" in cell for row in rows for cell in row)
    wb = load_workbook(io.BytesIO(admin.get(f"{base}/trial-balance?{q}&format=xlsx").content))
    assert wb.active.max_row > 5
    assert admin.get(f"{base}/income-statement?{q}&format=docx").status_code == 422
    assert admin.get(f"{base}/inexistente?{q}&format=pdf").status_code == 404
    assert admin.get(f"{base}/trial-balance?format=pdf").status_code == 422


def test_reversed_entries_within_period_are_not_cash_flows(admin, company):
    k = accounts_by_key(admin, company)
    post_entry(admin, company, "2025-01-02", "Capital", [
        {"account_id": k["caixa"]["id"], "debit": "1000"}, {"account_id": k["capital_social"]["id"], "credit": "1000"}])
    e = post_entry(admin, company, "2025-01-05", "Energia lançada em duplicidade", [
        {"account_id": k["despesa_energia"]["id"], "debit": "200"}, {"account_id": k["caixa"]["id"], "credit": "200"}])
    r = admin.post(f"/api/companies/{company}/entries/{e['id']}/reverse", json={"reason": "Duplicidade de lançamento"})
    assert r.status_code in (200, 201), r.text
    d = admin.get(f"/api/companies/{company}/reports/cash-flow-statement?start=2025-01-01&end=2025-12-31").json()
    assert d["confere"] is True
    op = next(a for a in d["atividades"] if a["atividade"] == "OPERACIONAL")
    assert op["linhas"] == []
    cf = admin.get(f"/api/companies/{company}/cash-flow?start=2025-01-01&end=2025-01-31").json()
    assert D(cf["meses"][0]["saidas"]) == 0 and D(cf["meses"][0]["entradas"]) == D("1000.00")


def test_statements_carry_accountant_and_legal_signatures(admin, company):
    k, c, ba, _ = _scenario(admin, company)
    base = f"/api/companies/{company}/reports/export"
    # Sem cadastro: linhas em branco para assinatura manual, sem inventar nomes
    sig = admin.get(f"/api/companies/{company}/reports/signatures").json()
    assert [s["faltando"] for s in sig] == [True, True] and sig[1]["cargo"].startswith("Contador(a) - CRC")
    body = admin.get(f"/api/companies/{company}").json()
    body.update({"responsavel_nome": "Maria Souza", "contador_nome": "Carlos Lima", "contador_crc": "1SP123456/O-0",
                 "contador_cpf": None, "responsavel_cpf": None})
    r = admin.put(f"/api/companies/{company}", json={k2: v for k2, v in body.items() if k2 in (
        "razao_social", "cnpj", "regime_tributario", "responsavel_nome", "contador_nome", "contador_crc")})
    assert r.status_code == 200, r.text
    sig = admin.get(f"/api/companies/{company}/reports/signatures").json()
    assert sig == [{"nome": "Maria Souza", "cargo": "Representante legal", "faltando": False},
                   {"nome": "Carlos Lima", "cargo": "Contador(a) - CRC 1SP123456/O-0", "faltando": False}]
    rows = list(csv.reader(io.StringIO(admin.get(f"{base}/balance-sheet?at=2025-12-31&format=csv").content.decode("utf-8-sig")), delimiter=";"))
    assert ["Maria Souza", "Carlos Lima"] in rows and ["Representante legal", "Contador(a) - CRC 1SP123456/O-0"] in rows
    wb = load_workbook(io.BytesIO(admin.get(f"{base}/income-statement?start=2025-01-01&end=2025-12-31&format=xlsx").content))
    values = [[c2.value for c2 in row] for row in wb.active.iter_rows()]
    assert any(v and v[0] == "Maria Souza" and v[1] == "Carlos Lima" for v in values)
    pdf = admin.get(f"{base}/balance-sheet?at=2025-12-31&format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    # O razão de uma conta não leva assinaturas
    rows = list(csv.reader(io.StringIO(admin.get(f"{base}/ledger?start=2025-01-01&end=2025-12-31&account_id={ba}&format=csv").content.decode("utf-8-sig")), delimiter=";"))
    assert ["Maria Souza", "Carlos Lima"] not in rows


def test_account_name_can_be_edited(admin, company):
    k = accounts_by_key(admin, company)
    acc = k["despesa_energia"]
    r = admin.patch(f"/api/companies/{company}/accounts/{acc['id']}", json={"name": "  Energia elétrica - matriz  "})
    assert r.status_code == 200, r.text
    assert r.json()["nome"] == "Energia elétrica - matriz" and r.json()["codigo"] == acc["codigo"]
    assert admin.patch(f"/api/companies/{company}/accounts/{acc['id']}", json={"name": " "}).status_code == 422
    assert admin.patch(f"/api/companies/{company}/accounts/{acc['id']}", json={"name": None}).status_code == 422
