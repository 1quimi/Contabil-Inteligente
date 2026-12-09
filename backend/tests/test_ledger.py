from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.services.common import valid_cnpj, valid_cpf
from app.services.ledger import Apportionment, split_apportionment
from app.services.common import DomainError
from tests.conftest import accounts_by_code, accounts_by_key, post_entry


def test_document_validators():
    assert valid_cnpj("11.222.333/0001-81")
    assert not valid_cnpj("11.222.333/0001-82")
    assert not valid_cnpj("00000000000000")
    assert valid_cpf("529.982.247-25")
    assert not valid_cpf("529.982.247-24")
    assert not valid_cpf("11111111111")


def test_default_chart_installed(admin, company):
    accs = accounts_by_code(admin, company)
    assert accs["1"]["tipo"] == "ATIVO" and not accs["1"]["analitica"]
    assert accs["2.3.1.01"]["tipo"] == "PATRIMONIO_LIQUIDO"
    assert accs["4.2.2.02"]["grupo_dre"] == "DESPESAS_OPERACIONAIS"
    assert accs["3.2.01"]["natureza"] == "D"


def test_balanced_entry_and_sequential_number(admin, company):
    k = accounts_by_key(admin, company)
    e1 = post_entry(admin, company, "2026-01-10", "Integralização de capital", [
        {"account_id": k["caixa"]["id"], "debit": "10000.00"},
        {"account_id": k["capital_social"]["id"], "credit": "10000.00"},
    ])
    e2 = post_entry(admin, company, "2026-01-11", "Venda à vista", [
        {"account_id": k["caixa"]["id"], "debit": "500"},
        {"account_id": k["receita_vendas"]["id"], "credit": "500"},
    ])
    assert e1["numero"] == 1 and e2["numero"] == 2
    assert Decimal(e1["total"]) == Decimal("10000.00")


def test_unbalanced_entry_rejected(admin, company):
    k = accounts_by_key(admin, company)
    r = admin.post(f"/api/companies/{company}/entries", json={"date": "2026-01-10", "history": "Errado", "lines": [
        {"account_id": k["caixa"]["id"], "debit": "100"},
        {"account_id": k["capital_social"]["id"], "credit": "99.99"},
    ]})
    assert r.status_code == 422
    assert "Partidas dobradas" in r.json()["detail"]


def test_line_with_both_sides_rejected(admin, company):
    k = accounts_by_key(admin, company)
    r = admin.post(f"/api/companies/{company}/entries", json={"date": "2026-01-10", "history": "Errado", "lines": [
        {"account_id": k["caixa"]["id"], "debit": "100", "credit": "100"},
        {"account_id": k["capital_social"]["id"], "credit": "100"},
    ]})
    assert r.status_code == 422


def test_synthetic_account_rejected(admin, company):
    accs = accounts_by_code(admin, company)
    r = admin.post(f"/api/companies/{company}/entries", json={"date": "2026-01-10", "history": "Errado", "lines": [
        {"account_id": accs["1.1.1"]["id"], "debit": "100"},
        {"account_id": accs["2.3.1.01"]["id"], "credit": "100"},
    ]})
    assert r.status_code == 422
    assert "sintética" in r.json()["detail"]


def test_closed_period_blocks_posting_and_reopen_requires_reason(admin, company):
    k = accounts_by_key(admin, company)
    post_entry(admin, company, "2026-01-10", "Capital", [
        {"account_id": k["caixa"]["id"], "debit": "100"}, {"account_id": k["capital_social"]["id"], "credit": "100"}])
    # Fevereiro não pode ser encerrado antes de janeiro
    r = admin.post(f"/api/companies/{company}/periods/2026/2/close")
    assert r.status_code == 409
    assert admin.post(f"/api/companies/{company}/periods/2026/1/close").status_code == 200
    r = admin.post(f"/api/companies/{company}/entries", json={"date": "2026-01-20", "history": "Tarde demais", "lines": [
        {"account_id": k["caixa"]["id"], "debit": "1"}, {"account_id": k["capital_social"]["id"], "credit": "1"}]})
    assert r.status_code == 409 and r.json()["code"] == "periodo_encerrado"
    assert admin.post(f"/api/companies/{company}/periods/2026/1/reopen", json={"reason": "curto"}).status_code == 422
    r = admin.post(f"/api/companies/{company}/periods/2026/1/reopen", json={"reason": "Ajuste de provisão solicitado pelo cliente"})
    assert r.status_code == 200 and r.json()["status"] == "ABERTO"
    audit = admin.get("/api/audit?action=periodo.reabrir").json()
    assert audit[0]["depois"]["justificativa"].startswith("Ajuste")


def test_reversal_creates_mirror_entry_and_blocks_double_reversal(admin, company):
    k = accounts_by_key(admin, company)
    e = post_entry(admin, company, "2026-01-10", "Pagamento energia", [
        {"account_id": k["despesa_energia"]["id"], "debit": "300"}, {"account_id": k["caixa"]["id"], "credit": "300"}])
    r = admin.post(f"/api/companies/{company}/entries/{e['id']}/reverse", json={"reason": "Lançado em duplicidade"})
    assert r.status_code == 201
    rev = r.json()
    assert rev["origem"] == "ESTORNO" and rev["estorno_de"] == e["id"]
    by_acc = {p["account_id"]: p for p in rev["partidas"]}
    assert Decimal(by_acc[k["despesa_energia"]["id"]]["credito"]) == 300
    orig = admin.get(f"/api/companies/{company}/entries/{e['id']}").json()
    assert orig["status"] == "ESTORNADO" and orig["estornado_por"] == rev["id"]
    assert admin.post(f"/api/companies/{company}/entries/{e['id']}/reverse", json={"reason": "de novo"}).status_code == 409
    assert admin.post(f"/api/companies/{company}/entries/{rev['id']}/reverse", json={"reason": "estornar estorno"}).status_code == 409
    tb = admin.get(f"/api/companies/{company}/reports/trial-balance?start=2026-01-01&end=2026-01-31").json()
    energia = next(l for l in tb["linhas"] if l["codigo"] == "4.2.2.02")
    assert Decimal(energia["saldo_atual"]["valor"]) == 0


def test_database_blocks_tampering(admin, company, db):
    """Mesmo com SQL direto, o banco impede alteração/exclusão e lançamentos desbalanceados."""
    k = accounts_by_key(admin, company)
    e = post_entry(admin, company, "2026-01-10", "Capital", [
        {"account_id": k["caixa"]["id"], "debit": "100"}, {"account_id": k["capital_social"]["id"], "credit": "100"}])
    for sql in [
        f"DELETE FROM journal_lines WHERE entry_id = {e['id']}",
        f"UPDATE journal_lines SET debit = 999 WHERE entry_id = {e['id']} AND debit > 0",
        f"DELETE FROM journal_entries WHERE id = {e['id']}",
        f"UPDATE journal_entries SET history = 'alterado' WHERE id = {e['id']}",
        "UPDATE audit_log SET action = 'x'",
        "DELETE FROM audit_log",
    ]:
        with pytest.raises(DBAPIError, match="CI_IMUTAVEL"):
            db.execute(text(sql))
        db.rollback()
    # Lançamento desbalanceado inserido direto no banco é rejeitado no commit
    db.execute(text(f"INSERT INTO journal_entries (company_id, number, date, history, origin, status, total) "
                    f"VALUES ({company}, 99, '2026-01-15', 'fraude', 'MANUAL', 'CONTABILIZADO', 50) RETURNING id"))
    eid = db.execute(text("SELECT id FROM journal_entries WHERE number = 99")).scalar()
    db.execute(text(f"INSERT INTO journal_lines (entry_id, company_id, account_id, debit, credit) VALUES ({eid}, {company}, {k['caixa']['id']}, 50, 0)"))
    with pytest.raises(DBAPIError, match="CI_PARTIDAS_DOBRADAS"):
        db.commit()
    db.rollback()


def test_apportionment_split_and_rateio_entry(admin, company):
    parts = split_apportionment(Decimal("100.00"), [Apportionment(1, Decimal("33.33")), Apportionment(2, Decimal("33.33")),
                                                    Apportionment(3, Decimal("33.34"))])
    assert sum(v for _, v in parts) == Decimal("100.00")
    with pytest.raises(DomainError):
        split_apportionment(Decimal("10"), [Apportionment(1, Decimal("50"))])
    cc = [admin.post(f"/api/companies/{company}/cost-centers", json={"code": c, "name": f"Centro {c}"}).json()["id"] for c in ("01", "02")]
    k = accounts_by_key(admin, company)
    e = post_entry(admin, company, "2026-01-10", "Aluguel rateado", [
        {"account_id": k["despesa_aluguel"]["id"], "debit": "1000.01",
         "rateio": [{"cost_center_id": cc[0], "percent": "60"}, {"cost_center_id": cc[1], "percent": "40"}]},
        {"account_id": k["caixa"]["id"], "credit": "1000.01"}])
    assert e["origem"] == "RATEIO"
    debits = sorted(Decimal(p["debito"]) for p in e["partidas"] if Decimal(p["debito"]) > 0)
    assert debits == [Decimal("400.00"), Decimal("600.01")] or sum(debits) == Decimal("1000.01")


def test_fiscal_year_closing_transfers_result(admin, company):
    k = accounts_by_key(admin, company)
    post_entry(admin, company, "2026-03-01", "Receita", [
        {"account_id": k["caixa"]["id"], "debit": "1000"}, {"account_id": k["receita_servicos"]["id"], "credit": "1000"}])
    post_entry(admin, company, "2026-03-02", "Despesa", [
        {"account_id": k["despesa_energia"]["id"], "debit": "250"}, {"account_id": k["caixa"]["id"], "credit": "250"}])
    r = admin.post(f"/api/companies/{company}/fiscal-years/2026/close")
    assert r.status_code == 200, r.text
    assert len(r.json()["lancamentos"]) == 2
    assert admin.post(f"/api/companies/{company}/fiscal-years/2026/close").status_code == 409
    bs = admin.get(f"/api/companies/{company}/reports/balance-sheet?at=2026-12-31").json()
    assert bs["fechado"]
    lucros = next(l for l in bs["passivo"] if l["codigo"] == "2.3.3.01")
    assert Decimal(lucros["saldo_atual"]) == Decimal("750.00")
    assert Decimal(bs["resultado_exercicio"]["saldo_atual"]) == 0
    # A DRE ignora os lançamentos de encerramento
    dre = admin.get(f"/api/companies/{company}/reports/income-statement?start=2026-01-01&end=2026-12-31").json()
    assert Decimal(dre["resultado_liquido"]) == Decimal("750.00")


def test_reverse_selected_entries_in_batch(admin, company):
    """Excluir lançamentos selecionados no Livro Diário: cada um é estornado com o motivo; estornos não podem ser selecionados."""
    c = f"/api/companies/{company}"
    k = accounts_by_key(admin, company)
    ids = [post_entry(admin, company, f"2026-02-{d:02d}", f"Venda {d}", [
        {"account_id": k["caixa"]["id"], "debit": "100"}, {"account_id": k["receita_vendas"]["id"], "credit": "100"}])["id"]
        for d in (1, 2, 3)]
    r = admin.post(f"{c}/entries/reverse-batch", json={"ids": ids[:2], "reason": "Lançamentos em duplicidade"})
    assert r.status_code == 200 and r.json() == {"estornados": 2, "nao_estornados": 0, "mensagens": []}
    book = {e["id"]: e for e in admin.get(f"{c}/reports/journal", params={"start": "2026-02-01", "end": "2026-02-28"}).json()}
    assert book[ids[0]]["status"] == "ESTORNADO" and book[ids[2]]["status"] == "CONTABILIZADO"
    estornos = [e for e in book.values() if e["estorno_de"]]
    assert sorted(e["estorno_de"] for e in estornos) == ids[:2]
    # já estornado e estorno: ficam como estão, com o motivo
    r = admin.post(f"{c}/entries/reverse-batch", json={"ids": [ids[0], estornos[0]["id"], ids[2]], "reason": "Teste em lote"}).json()
    assert r["estornados"] == 1 and r["nao_estornados"] == 2 and "já foi estornado" in r["mensagens"][0]
    assert admin.post(f"{c}/entries/reverse-batch", json={"ids": [ids[2]], "reason": "x"}).status_code == 422


def test_reverse_all_entries_updates_trial_balance(admin, company):
    """Excluir todos os lançamentos do filtro: estorna tudo (baixas antes dos títulos) e o balancete volta a zero."""
    from tests.test_finance import _party, _title
    c = f"/api/companies/{company}"
    k = accounts_by_key(admin, company)
    post_entry(admin, company, "2026-03-02", "Venda", [
        {"account_id": k["caixa"]["id"], "debit": "300"}, {"account_id": k["receita_vendas"]["id"], "credit": "300"}])
    f = _party(admin, company)
    t = _title(admin, company, amount="1000.00", due_date="2026-03-10", issue_date="2026-03-01",
               account_id=k["despesa_servicos_terceiros"]["id"], party_id=f["id"])[0]
    assert admin.post(f"{c}/titles/{t['id']}/settlements", json={"date": "2026-03-10", "principal": "1000"}).status_code == 201
    prev = admin.get(f"{c}/entries/reverse-all/preview", params={"start": "2026-03-01", "end": "2026-03-31"}).json()
    assert prev["lancamentos"] == 3 and prev["em_periodo_encerrado"] == 0
    body = {"start": "2026-03-01", "end": "2026-03-31", "reason": "Refazer a contabilidade de março", "confirmacao": "excluir?"}
    assert admin.post(f"{c}/entries/reverse-all", json=body).status_code == 422
    r = admin.post(f"{c}/entries/reverse-all", json={**body, "confirmacao": "EXCLUIR"})
    assert r.status_code == 200 and r.json()["estornados"] == 3 and r.json()["nao_estornados"] == 0, r.text
    assert admin.get(f"{c}/entries", params={"status": "ATIVOS", "start": "2026-03-01", "end": "2026-03-31"}).json()["total"] == 0
    bal = admin.get(f"{c}/reports/trial-balance", params={"start": "2026-03-01", "end": "2026-03-31"})
    assert bal.status_code == 200, bal.text
    assert all(Decimal(str(x["saldo_atual"]["valor"])) == 0 for x in bal.json()["linhas"]), bal.json()["linhas"]
    assert admin.get(f"{c}/titles/{t['id']}").json()["status"] == "CANCELADO"


def test_purge_reversed_pairs(admin, company, db):
    """Apagar estornos: some o par lançamento + estorno, os saldos não mudam, a auditoria guarda o conteúdo e a numeração
    não é reaproveitada. Lançamento ativo, período encerrado e SQL direto sem o expurgo continuam protegidos."""
    from tests.test_finance import _party, _title
    c = f"/api/companies/{company}"
    k = accounts_by_key(admin, company)
    keep = post_entry(admin, company, "2026-03-02", "Venda que fica", [
        {"account_id": k["caixa"]["id"], "debit": "300"}, {"account_id": k["receita_vendas"]["id"], "credit": "300"}])
    gone = post_entry(admin, company, "2026-03-03", "Venda duplicada", [
        {"account_id": k["caixa"]["id"], "debit": "80"}, {"account_id": k["receita_vendas"]["id"], "credit": "80"}])
    f = _party(admin, company)
    t = _title(admin, company, amount="1000.00", due_date="2026-03-10", issue_date="2026-03-01",
               account_id=k["despesa_servicos_terceiros"]["id"], party_id=f["id"])[0]
    assert admin.post(f"{c}/titles/{t['id']}/settlements", json={"date": "2026-03-10", "principal": "1000"}).status_code == 201
    # Fevereiro: par estornado em período que depois é encerrado (fica)
    old = post_entry(admin, company, "2026-02-05", "Antigo", [
        {"account_id": k["caixa"]["id"], "debit": "10"}, {"account_id": k["receita_vendas"]["id"], "credit": "10"}])
    assert admin.post(f"{c}/entries/{old['id']}/reverse", json={"reason": "Teste antigo"}).status_code == 201
    assert admin.post(f"{c}/periods/2026/1/close").status_code == 200
    assert admin.post(f"{c}/periods/2026/2/close").status_code == 200
    assert admin.post(f"{c}/entries/{gone['id']}/reverse", json={"reason": "Duplicada"}).status_code == 201
    # título: estorna a baixa e depois o título (dois pares, um deles de baixa)
    ativos = admin.get(f"{c}/entries", params={"status": "ATIVOS", "start": "2026-03-01", "end": "2026-03-31"}).json()["itens"]
    ids = sorted((e["id"] for e in ativos if e["id"] != keep["id"]), reverse=True)  # baixa antes do título
    r = admin.post(f"{c}/entries/reverse-batch", json={"ids": ids, "reason": "Refazer"})
    assert r.json()["estornados"] == 2, r.text
    bal_before = admin.get(f"{c}/reports/trial-balance", params={"start": "2026-01-01", "end": "2026-12-31"}).json()["linhas"]
    max_before = max(e["numero"] for e in admin.get(f"{c}/entries", params={"limit": 500}).json()["itens"])

    prev = admin.get(f"{c}/entries/purge-reversals/preview").json()
    assert prev["pares"] == 3 and prev["bloqueados"] == 1 and prev["motivos_bloqueio"] == {"período encerrado": 1}, prev
    body = {"reason": "Limpar o livro", "confirmacao": "excluir"}
    assert admin.post(f"{c}/entries/purge-reversals", json=body).status_code == 422
    r = admin.post(f"{c}/entries/purge-reversals", json={**body, "confirmacao": "APAGAR"})
    assert r.status_code == 200 and r.json()["pares"] == 3 and r.json()["lancamentos"] == 6, r.text

    itens = admin.get(f"{c}/entries", params={"limit": 500}).json()["itens"]
    assert {e["historico"] for e in itens if e["data"].startswith("2026-03")} == {"Venda que fica"}
    assert sum(1 for e in itens if e["data"].startswith("2026-02")) == 2  # período encerrado não muda
    bal_after = admin.get(f"{c}/reports/trial-balance", params={"start": "2026-01-01", "end": "2026-12-31"}).json()["linhas"]
    nz = lambda rows: {x["codigo"]: x["saldo_atual"] for x in rows if Decimal(str(x["saldo_atual"]["valor"])) != 0}
    assert nz(bal_after) == nz(bal_before) and nz(bal_after)
    t2 = admin.get(f"{c}/titles/{t['id']}").json()
    assert t2["status"] == "CANCELADO"
    # auditoria com o conteúdo do par
    row = db.execute(text("SELECT before FROM audit_log WHERE action = 'lancamento.apagar_estorno' "
                          f"AND entity_id = '{gone['id']}'")).scalar()
    assert row["lancamento"]["historico"] == "Venda duplicada" and row["estorno"]["partidas"]
    # numeração nunca reaproveitada
    new = post_entry(admin, company, "2026-03-20", "Depois do expurgo", [
        {"account_id": k["caixa"]["id"], "debit": "5"}, {"account_id": k["receita_vendas"]["id"], "credit": "5"}])
    assert new["numero"] == max_before + 1
    # sem o expurgo ligado, o banco continua recusando
    with pytest.raises(DBAPIError, match="CI_IMUTAVEL"):
        db.execute(text(f"DELETE FROM journal_lines WHERE entry_id = {keep['id']}"))
    db.rollback()
    db.execute(text("SELECT set_config('ci.expurgo_estornos', 'on', true)"))
    with pytest.raises(DBAPIError, match="CI_IMUTAVEL"):  # lançamento ativo não sai nem com o expurgo ligado
        db.execute(text(f"DELETE FROM journal_entries WHERE id = {keep['id']}"))
    db.rollback()
    assert admin.post(f"{c}/entries/purge-reversals", json={**body, "confirmacao": "APAGAR"}).status_code == 409


def test_reversed_closing_does_not_inflate_dashboard(admin, company):
    """Encerramento do exercício estornado: o painel, a DRE e o Fator R não podem contar só o estorno (o resultado do ano
    caía inteiro em dezembro e o acumulado saía em dobro)."""
    c = f"/api/companies/{company}"
    k = accounts_by_key(admin, company)
    post_entry(admin, company, "2026-11-10", "Serviço", [
        {"account_id": k["caixa"]["id"], "debit": "1000"}, {"account_id": k["receita_vendas"]["id"], "credit": "1000"}])
    r = admin.post(f"{c}/fiscal-years/2026/close")
    assert r.status_code in (200, 201), r.text
    for e in admin.get(f"{c}/entries", params={"origin": "ENCERRAMENTO"}).json()["itens"]:
        assert admin.post(f"{c}/entries/{e['id']}/reverse", json={"reason": "Refazer apuração"}).status_code == 201
    d = admin.get(f"{c}/dashboard", params={"year": 2026, "month": 12}).json()
    assert Decimal(str(d["receitas_mes"])) == 0 and Decimal(str(d["resultado_mes"])) == 0, d
    assert Decimal(str(d["resultado_acumulado_ano"])) == Decimal("1000"), d
    nov = next(x for x in d["serie_mensal"] if x["mes"] == "2026-11")
    assert Decimal(str(nov["receitas"])) == Decimal("1000")
