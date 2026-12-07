from datetime import date, timedelta
from decimal import Decimal

from tests.conftest import accounts_by_key, ofx, post_entry

D = Decimal


def _party(client, company, kind="FORNECEDOR", name="Fornecedor Beta Ltda", document=None):
    r = client.post(f"/api/companies/{company}/parties", json={"kind": kind, "name": name, "document": document})
    assert r.status_code == 201, r.text
    return r.json()


def _title(client, company, expect=201, **kw):
    body = {"kind": "PAGAR", "description": "Aluguel da sede", "amount": "1000.00", "issue_date": "2026-01-02",
            "due_date": "2026-01-10", **kw}
    r = client.post(f"/api/companies/{company}/titles", json=body)
    assert r.status_code == expect, r.text
    return r.json()


def test_party_validation_and_uniqueness(admin, company):
    r = admin.post(f"/api/companies/{company}/parties", json={"kind": "CLIENTE", "name": "Cliente X", "document": "11.222.333/0001-00"})
    assert r.status_code == 422
    _party(admin, company, "CLIENTE", "Cliente Alfa", "11.444.777/0001-61")
    r = admin.post(f"/api/companies/{company}/parties", json={"kind": "AMBOS", "name": "Outro", "document": "11444777000161"})
    assert r.status_code == 409
    _party(admin, company, "FORNECEDOR", "Fornecedor PF", "529.982.247-25")
    names = [p["nome"] for p in admin.get(f"/api/companies/{company}/parties?kind=CLIENTE").json()]
    assert names == ["Cliente Alfa"]


def test_installments_accrual_and_settlement_with_charges(admin, company):
    k = accounts_by_key(admin, company)
    f = _party(admin, company)
    titles = _title(admin, company, party_id=f["id"], account_id=k["despesa_aluguel"]["id"], amount="1000.00", installments=3,
                    late_fee_pct="2", monthly_interest_pct="1")
    assert [t["valor"] for t in titles] == ["333.33", "333.33", "333.34"]
    assert [t["vencimento"] for t in titles] == ["2026-01-10", "2026-02-10", "2026-03-10"]
    assert all(t["lancamento_competencia"] for t in titles)
    # Competência: despesa reconhecida integralmente e fornecedor a pagar
    dre = admin.get(f"/api/companies/{company}/reports/income-statement?start=2026-01-01&end=2026-01-31").json()
    assert D(dre["resultado_liquido"]) == D("-1000.00")

    t1 = titles[0]
    ch = admin.get(f"/api/companies/{company}/titles/{t1['id']}/charges?date=2026-01-25").json()
    assert ch["dias_atraso"] == 15
    assert D(ch["multa"]) == D("6.67")  # 2% de 333,33
    assert D(ch["juros"]) == D("1.67")  # 1% a.m. pro rata 15 dias
    # Pagamento parcial com juros e multa pelo caixa
    r = admin.post(f"/api/companies/{company}/titles/{t1['id']}/settlements",
                   json={"date": "2026-01-25", "principal": "200.00", "interest": "1.67", "fine": "6.67"})
    assert r.status_code == 201, r.text
    assert D(r.json()["total"]) == D("208.34")
    t = admin.get(f"/api/companies/{company}/titles/{t1['id']}").json()
    assert t["status"] == "PARCIAL" and D(t["em_aberto"]) == D("133.33")
    # Principal maior que o saldo é recusado
    r = admin.post(f"/api/companies/{company}/titles/{t1['id']}/settlements", json={"date": "2026-01-26", "principal": "500"})
    assert r.status_code == 422
    # Quitação com desconto
    r = admin.post(f"/api/companies/{company}/titles/{t1['id']}/settlements",
                   json={"date": "2026-01-26", "principal": "133.33", "discount": "3.33"})
    assert r.status_code == 201
    assert admin.get(f"/api/companies/{company}/titles/{t1['id']}").json()["status"] == "QUITADO"

    tb = {l["codigo"]: l for l in admin.get(f"/api/companies/{company}/reports/trial-balance?start=2026-01-01&end=2026-01-31").json()["linhas"]}
    assert D(tb["4.3.02"]["debitos"]) == D("1.67")
    assert D(tb["4.3.04"]["debitos"]) == D("6.67")
    assert D(tb["3.3.03"]["creditos"]) == D("3.33")
    assert D(tb["2.1.1.01"]["debitos"]) == D("333.33")
    assert D(tb["1.1.1.01"]["creditos"]) == D("338.34")

    # Estorno da última baixa reabre o título e mantém a trilha (lançamento de estorno)
    sets = admin.get(f"/api/companies/{company}/titles/{t1['id']}").json()["baixas"]
    r = admin.post(f"/api/companies/{company}/settlements/{sets[-1]['id']}/reverse", json={"reason": "Pagamento em duplicidade"})
    assert r.status_code == 200, r.text
    t = admin.get(f"/api/companies/{company}/titles/{t1['id']}").json()
    assert t["status"] == "PARCIAL" and D(t["em_aberto"]) == D("133.33")
    assert [b["status"] for b in t["baixas"]] == ["ATIVA", "ESTORNADA"]
    # Não cancela título com baixa ativa
    r = admin.post(f"/api/companies/{company}/titles/{t1['id']}/cancel", json={"reason": "Contrato rescindido"})
    assert r.status_code == 409
    # Cancela outra parcela: estorna a competência
    r = admin.post(f"/api/companies/{company}/titles/{titles[2]['id']}/cancel", json={"reason": "Contrato rescindido"})
    assert r.status_code == 200 and r.json()["status"] == "CANCELADO"
    dre = admin.get(f"/api/companies/{company}/reports/income-statement?start=2026-01-01&end=2026-12-31").json()
    assert D(dre["resultado_liquido"]) == D("-666.66") - D("1.67") - D("6.67")


def test_receivable_with_recurrence_and_reversal_from_entries(admin, company):
    k = accounts_by_key(admin, company)
    c = _party(admin, company, "CLIENTE", "Cliente Alfa")
    titles = _title(admin, company, kind="RECEBER", party_id=c["id"], account_id=k["receita_servicos"]["id"], amount="500",
                    recurrence=3, description="Mensalidade de consultoria")
    assert [t["valor"] for t in titles] == ["500.00"] * 3
    r = admin.post(f"/api/companies/{company}/titles/{titles[0]['id']}/settlements", json={"date": "2026-01-10", "principal": "500"})
    s = r.json()
    # Estornar o lançamento da baixa diretamente em Lançamentos mantém o título coerente
    r = admin.post(f"/api/companies/{company}/entries/{s['lancamento_id']}/reverse", json={"reason": "Lançado na conta errada"})
    assert r.status_code in (200, 201), r.text
    t = admin.get(f"/api/companies/{company}/titles/{titles[0]['id']}").json()
    assert t["status"] == "ABERTO" and t["baixas"][0]["status"] == "ESTORNADA"


def test_settle_from_bank_transaction_reconciles(admin, company):
    k = accounts_by_key(admin, company)
    admin.post(f"/api/companies/{company}/bank-accounts", json={"bank_code": "341", "agency": "1234", "account_number": "567890"})
    # Dois títulos do mesmo cliente, valor e vencimento: a baixa automática não escolhe, fica para o usuário
    c = _party(admin, company, "CLIENTE", "Cliente Beta")
    t = _title(admin, company, kind="RECEBER", party_id=c["id"], account_id=k["receita_servicos"]["id"], amount="5000",
               due_date="2026-01-05", description="Serviços de dezembro")[0]
    t2 = _title(admin, company, kind="RECEBER", party_id=c["id"], account_id=k["receita_servicos"]["id"], amount="5000",
                due_date="2026-01-05")[0]
    admin.post(f"/api/companies/{company}/ofx-imports", files={"file": ("x.ofx", ofx("itau_sgml.ofx"))})
    txs = {t["descricao"]: t for t in admin.get(f"/api/companies/{company}/bank-transactions").json()["itens"]}
    tx = txs["PIX RECEBIDO CLIENTE ALFA SERVICOS"]
    assert tx["status"] == "PENDENTE"
    cands = admin.get(f"/api/companies/{company}/bank-transactions/{tx['id']}/title-candidates").json()
    assert [x["id"] for x in cands] == [t["id"], t2["id"]]
    # Valor divergente é recusado
    r = admin.post(f"/api/companies/{company}/titles/{t['id']}/settlements",
                   json={"principal": "4000", "bank_transaction_id": tx["id"]})
    assert r.status_code == 422
    r = admin.post(f"/api/companies/{company}/titles/{t['id']}/settlements", json={"principal": "5000", "bank_transaction_id": tx["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["data"] == "2026-01-05"
    txs = {x["descricao"]: x for x in admin.get(f"/api/companies/{company}/bank-transactions").json()["itens"]}
    assert txs["PIX RECEBIDO CLIENTE ALFA SERVICOS"]["status"] in ("CONTABILIZADO", "CONCILIADO")
    assert admin.get(f"/api/companies/{company}/titles/{t['id']}").json()["status"] == "QUITADO"
    # A mesma movimentação não pode baixar outro título
    r = admin.post(f"/api/companies/{company}/titles/{t2['id']}/settlements", json={"principal": "5000", "bank_transaction_id": tx["id"]})
    assert r.status_code == 409


def test_transfer_cash_flow_and_aging(admin, company):
    k = accounts_by_key(admin, company)
    a = admin.post(f"/api/companies/{company}/bank-accounts", json={"bank_code": "341", "agency": "1234", "account_number": "567890"}).json()
    b = admin.post(f"/api/companies/{company}/bank-accounts", json={"bank_code": "001", "agency": "0001", "account_number": "11111"}).json()
    post_entry(admin, company, "2026-01-02", "Integralização de capital", [
        {"account_id": a["conta_contabil"]["id"], "debit": "10000"}, {"account_id": k["capital_social"]["id"], "credit": "10000"}])
    r = admin.post(f"/api/companies/{company}/transfers", json={"from_bank_account_id": a["id"], "to_bank_account_id": b["id"],
                                                               "date": "2026-01-05", "amount": "2500"})
    assert r.status_code == 201, r.text
    r = admin.post(f"/api/companies/{company}/transfers", json={"from_bank_account_id": a["id"], "to_bank_account_id": a["id"],
                                                               "date": "2026-01-05", "amount": "1"})
    assert r.status_code == 422

    today = date.today()
    c = _party(admin, company, "CLIENTE", "Cliente Devedor")
    _title(admin, company, kind="RECEBER", party_id=c["id"], account_id=k["receita_servicos"]["id"], amount="300",
           issue_date=(today - timedelta(days=50)).isoformat(), due_date=(today - timedelta(days=45)).isoformat())
    _title(admin, company, kind="RECEBER", party_id=c["id"], account_id=k["receita_servicos"]["id"], amount="700",
           issue_date=today.isoformat(), due_date=(today + timedelta(days=10)).isoformat())
    ag = admin.get(f"/api/companies/{company}/aging?kind=RECEBER").json()
    faixas = {f["chave"]: f for f in ag["faixas"]}
    assert D(faixas["31_60"]["valor"]) == D("300.00") and D(faixas["a_vencer"]["valor"]) == D("700.00")
    assert D(ag["indice_inadimplencia"]) == D("30.00")
    assert ag["maiores_devedores"][0]["nome"] == "Cliente Devedor"

    cf = admin.get(f"/api/companies/{company}/cash-flow?start=2026-01-01&end=2026-01-31").json()
    jan = cf["meses"][0]
    # Transferência entre contas próprias não é entrada nem saída
    assert D(jan["entradas"]) == D("10000.00") and D(jan["saidas"]) == D("0.00")
    summary = admin.get(f"/api/companies/{company}/finance-summary").json()
    assert D(summary["receber"]["vencido"]) == D("300.00") and summary["receber"]["titulos_vencidos"] == 1


def test_finance_permissions(admin, company):
    from tests.test_auth_security import _user
    uid, cli = _user(admin, "cliente@empresa.com", "CLIENTE")
    assert admin.put(f"/api/users/{uid}/access", json=[{"company_id": company, "role": "CLIENTE"}]).status_code == 200
    assert cli.get(f"/api/companies/{company}/titles?kind=PAGAR").status_code == 200
    r = cli.post(f"/api/companies/{company}/parties", json={"kind": "CLIENTE", "name": "Tentativa"})
    assert r.status_code == 403
    assert admin.put(f"/api/users/{uid}/access", json=[{"company_id": company, "role": "DP"}]).status_code == 200
    assert cli.get(f"/api/companies/{company}/titles?kind=PAGAR").status_code == 403
