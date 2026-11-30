from decimal import Decimal

from tests.conftest import accounts_by_key, ofx, post_entry


def _setup_bank(client, company):
    r = client.post(f"/api/companies/{company}/bank-accounts", json={"bank_code": "341", "agency": "1234", "account_number": "567890"})
    return r.json()


def _txs(client, company):
    return {t["descricao"]: t for t in client.get(f"/api/companies/{company}/bank-transactions").json()["itens"]}


def test_auto_reconcile_only_safe_matches_and_reports_differences(admin, company):
    k = accounts_by_key(admin, company)
    ba = _setup_bank(admin, company)
    bank_acc = ba["conta_contabil"]["id"]
    # Lançamentos contábeis feitos antes do extrato
    post_entry(admin, company, "2026-01-04", "Recebimento cliente Alfa", [
        {"account_id": bank_acc, "debit": "5000"}, {"account_id": k["clientes"]["id"], "credit": "5000"}])
    post_entry(admin, company, "2026-01-11", "Conta de energia", [
        {"account_id": k["despesa_energia"]["id"], "debit": "350.45"}, {"account_id": bank_acc, "credit": "350.45"}])
    # Dois lançamentos de mesmo valor: ambíguo para o PIX de 180,00 -> não concilia automaticamente
    for d in ("2026-01-24", "2026-01-26"):
        post_entry(admin, company, d, "Pagamento prestador", [
            {"account_id": k["despesa_servicos_terceiros"]["id"], "debit": "180"}, {"account_id": bank_acc, "credit": "180"}])
    # Tarifa lançada com valor divergente
    post_entry(admin, company, "2026-01-12", "Tarifa", [
        {"account_id": k["despesa_tarifas"]["id"], "debit": "49.00"}, {"account_id": bank_acc, "credit": "49.00"}])
    admin.post(f"/api/companies/{company}/ofx-imports", files={"file": ("x.ofx", ofx("itau_sgml.ofx"))})

    r = admin.post(f"/api/companies/{company}/bank-accounts/{ba['id']}/reconciliation/auto")
    assert r.json()["conciliadas"] == 2
    tx = _txs(admin, company)
    assert tx["PIX RECEBIDO CLIENTE ALFA SERVICOS"]["status"] == "CONCILIADO"
    assert tx["PAGTO ENEL SP CONTA ENERGIA 01/2026"]["status"] == "CONCILIADO"
    assert tx["PIX ENVIADO JOAO DA SILVA ME"]["status"] == "PENDENTE"

    s = admin.get(f"/api/companies/{company}/bank-accounts/{ba['id']}/reconciliation?start=2026-01-01&end=2026-01-31").json()
    assert s["pendentes"] == 4 and s["conciliados"] == 2
    div = [d for d in s["divergencias"] if d["transaction_id"] == tx["TARIFA PACOTE DE SERVICOS"]["id"]]
    assert div and Decimal(div[0]["diferenca"]) == Decimal("0.90")
    assert len(s["lancamentos_sem_extrato"]) == 3
    assert Decimal(s["saldo"]["saldo_banco"]) == Decimal("23219.65")
    assert Decimal(s["saldo"]["diferenca"]) == Decimal("23219.65") - Decimal(s["saldo"]["saldo_contabil"])

    # Conciliação manual com valor divergente é recusada
    lines = s["lancamentos_sem_extrato"]
    tarifa_line = next(l for l in lines if l["historico"] == "Tarifa")
    r = admin.post(f"/api/companies/{company}/reconciliations",
                   json={"transaction_id": tx["TARIFA PACOTE DE SERVICOS"]["id"], "line_id": tarifa_line["line_id"]})
    assert r.status_code == 422 and r.json()["code"] == "divergencia_valor"
    # Conciliação manual do PIX com um dos candidatos e desfazer
    pix_line = next(l for l in lines if l["historico"] == "Pagamento prestador")
    pix_id = tx["PIX ENVIADO JOAO DA SILVA ME"]["id"]
    assert admin.post(f"/api/companies/{company}/reconciliations", json={"transaction_id": pix_id, "line_id": pix_line["line_id"]}).status_code == 201
    assert admin.delete(f"/api/companies/{company}/reconciliations/by-transaction/{pix_id}").status_code == 200
    assert _txs(admin, company)["PIX ENVIADO JOAO DA SILVA ME"]["status"] == "PENDENTE"


def test_reversing_generated_entry_returns_transaction_to_pending(admin, company):
    k = accounts_by_key(admin, company)
    _setup_bank(admin, company)
    admin.post(f"/api/companies/{company}/ofx-imports", files={"file": ("x.ofx", ofx("itau_sgml.ofx"))})
    t = _txs(admin, company)["TARIFA PACOTE DE SERVICOS"]
    eid = admin.post(f"/api/companies/{company}/bank-transactions/{t['id']}/approve",
                     json={"account_id": k["despesa_tarifas"]["id"]}).json()["lancamento_id"]
    assert _txs(admin, company)["TARIFA PACOTE DE SERVICOS"]["status"] == "CONTABILIZADO"
    assert admin.delete(f"/api/companies/{company}/reconciliations/by-transaction/{t['id']}").status_code == 422
    admin.post(f"/api/companies/{company}/entries/{eid}/reverse", json={"reason": "Conta errada"})
    assert _txs(admin, company)["TARIFA PACOTE DE SERVICOS"]["status"] == "PENDENTE"


def _scenario(client, company):
    k = accounts_by_key(client, company)
    E = lambda d, h, dr, cr, v: post_entry(client, company, d, h, [{"account_id": k[dr]["id"], "debit": v}, {"account_id": k[cr]["id"], "credit": v}])
    E("2026-01-02", "Integralização de capital", "caixa", "capital_social", "50000")
    E("2026-01-05", "Compra de mercadorias a prazo", "estoque_mercadorias", "fornecedores", "8000")
    E("2026-01-10", "Venda de serviços a prazo", "clientes", "receita_servicos", "12000")
    E("2026-01-10", "DAS sobre faturamento", "deducao_simples", "simples_recolher", "720")
    E("2026-01-20", "Aluguel do mês", "despesa_aluguel", "caixa", "2500")
    E("2026-01-25", "Tarifa bancária", "despesa_tarifas", "caixa", "80")
    E("2026-02-10", "Recebimento de cliente", "caixa", "clientes", "12000")
    E("2026-02-15", "Venda de mercadorias", "caixa", "receita_vendas", "3000")
    E("2026-02-15", "Custo das mercadorias vendidas", "cmv", "estoque_mercadorias", "1800")
    return k


def test_trial_balance_balance_sheet_and_dre(admin, company):
    _scenario(admin, company)
    tb = admin.get(f"/api/companies/{company}/reports/trial-balance?start=2026-02-01&end=2026-02-28").json()
    assert tb["fechado"] and tb["total_debitos"] == tb["total_creditos"] == "16800.00"
    caixa = next(l for l in tb["linhas"] if l["codigo"] == "1.1.1.01")
    assert caixa["saldo_anterior"] == {"valor": "47420.00", "dc": "D"}
    assert caixa["saldo_atual"] == {"valor": "62420.00", "dc": "D"}
    root = next(l for l in tb["linhas"] if l["codigo"] == "1")
    assert root["analitica"] is False

    bs = admin.get(f"/api/companies/{company}/reports/balance-sheet?at=2026-02-28&compare_at=2026-01-31").json()
    assert bs["fechado"] and bs["fechado_comparativo"]
    assert bs["totais"]["ativo"] == "68620.00"
    # Resultado acumulado: 12000 - 720 - 2500 - 80 + 3000 - 1800 = 9900
    assert bs["resultado_exercicio"]["saldo_atual"] == "9900.00"
    assert bs["resultado_exercicio"]["comparativo"] == "8700.00"
    assert bs["totais"]["patrimonio_liquido"] == "59900.00"
    assert bs["totais_comparativo"]["ativo"] == bs["totais_comparativo"]["passivo_mais_pl"]

    dre = admin.get(f"/api/companies/{company}/reports/income-statement?start=2026-01-01&end=2026-02-28"
                    "&compare_start=2026-01-01&compare_end=2026-01-31").json()
    v = {l["chave"]: Decimal(l["valor"]) for l in dre["linhas"]}
    assert v["RECEITA_BRUTA"] == 15000 and v["DEDUCOES"] == -720 and v["RECEITA_LIQUIDA"] == 14280
    assert v["CUSTOS"] == -1800 and v["LUCRO_BRUTO"] == 12480
    assert v["DESPESAS_OPERACIONAIS"] == -2500 and v["DESPESAS_FINANCEIRAS"] == -80
    assert v["RESULTADO_LIQUIDO"] == 9900
    c = {l["chave"]: Decimal(l["comparativo"]) for l in dre["linhas"]}
    assert c["RESULTADO_LIQUIDO"] == 8700


def test_journal_and_ledger_books(admin, company):
    k = _scenario(admin, company)
    diario = admin.get(f"/api/companies/{company}/reports/journal?start=2026-01-01&end=2026-01-31").json()
    assert [e["numero"] for e in diario] == [1, 2, 3, 4, 5, 6]
    razao = admin.get(f"/api/companies/{company}/reports/ledger/{k['caixa']['id']}?start=2026-02-01&end=2026-02-28").json()
    assert razao["saldo_anterior"]["valor"] == "47420.00"
    assert razao["saldo_final"] == {"valor": "62420.00", "dc": "D"}
    # Razão de conta sintética agrega as filhas
    accs = {a["codigo"]: a for a in admin.get(f"/api/companies/{company}/accounts").json()}
    disp = admin.get(f"/api/companies/{company}/reports/ledger/{accs['1.1.1']['id']}?start=2026-01-01&end=2026-02-28").json()
    assert disp["saldo_final"]["valor"] == "62420.00"


def test_dashboard_uses_only_ledger_data(admin, company):
    _scenario(admin, company)
    d = admin.get(f"/api/companies/{company}/dashboard?year=2026&month=2").json()
    assert d["receitas_mes"] == "3000.00" and d["despesas_mes"] == "1800.00" and d["resultado_mes"] == "1200.00"
    assert d["resultado_acumulado_ano"] == "9900.00"
    assert d["lancamentos_total"] == 9
    jan = next(s for s in d["serie_mensal"] if s["mes"] == "2026-01")
    assert jan["resultado"] == "8700.00"
    ov = admin.get("/api/overview").json()
    assert ov["empresas"] == 1 and ov["lancamentos"] == 9
