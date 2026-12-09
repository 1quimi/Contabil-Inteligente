from datetime import date
from decimal import Decimal

import pytest

from app.services.common import DomainError
from app.services.ofx import parse_amount, parse_ofx
from tests.conftest import accounts_by_key, ofx, post_entry


def test_parse_sgml_brazilian_file():
    f = parse_ofx(ofx("itau_sgml.ofx"))
    assert f.org == "ITAU" and f.bank_name == "Itaú Unibanco"
    st = f.statements[0]
    assert st.bank_id == "0341" and st.account_id == "567890"
    assert st.start_date == date(2026, 1, 1) and st.end_date == date(2026, 1, 31)
    assert st.ledger_balance == Decimal("23219.65")
    assert len(st.transactions) == 6
    t0, _, tarifa, ted = st.transactions[:4]
    assert t0.amount == Decimal("5000.00") and t0.fitid == "20260105001"
    assert ted.amount == Decimal("-1200.00")  # "1.200,00" com vírgula decimal
    assert ted.description == "TED MESMA TITULARIDADE"  # <NAME> vazio não quebra a leitura
    assert tarifa.checknum == "778"


def test_parse_xml_ofx_v2_and_identical_rows_without_fitid():
    f = parse_ofx(ofx("xml_v2.ofx"))
    st = f.statements[0]
    assert f.bank_name == "Nubank"
    assert st.transactions[0].description == "Pagamento de boleto - SABESP Água"
    a, b = st.transactions[1], st.transactions[2]
    assert a.fitid is None and a.dedupe_key != b.dedupe_key  # duas compras iguais no mesmo dia são distintas


@pytest.mark.parametrize("raw,val", [("1.234,56", "1234.56"), ("-1,234.56", "-1234.56"), ("-10", "-10.00"), ("+3,5", "3.50")])
def test_parse_amount_formats(raw, val):
    assert parse_amount(raw) == Decimal(val)


def test_invalid_file():
    with pytest.raises(DomainError):
        parse_ofx(b"isto nao e um ofx")


def _bank(client, company, code="341", agency="1234", number="56789-0"):
    r = client.post(f"/api/companies/{company}/bank-accounts", json={"bank_code": code, "agency": agency, "account_number": number})
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, company, name, bank_account_id=None, expect=201):
    data = {"bank_account_id": str(bank_account_id)} if bank_account_id else {}
    r = client.post(f"/api/companies/{company}/ofx-imports", files={"file": (name, ofx(name), "application/x-ofx")}, data=data)
    assert r.status_code == expect, r.text
    return r.json()


def _txs(client, company, **params):
    return client.get(f"/api/companies/{company}/bank-transactions", params=params).json()["itens"]


def test_import_identifies_account_and_skips_duplicates(admin, company):
    # Sem conta cadastrada o sistema pede para escolher, informando os dados do arquivo
    r = admin.post(f"/api/companies/{company}/ofx-imports", files={"file": ("itau_sgml.ofx", ofx("itau_sgml.ofx"))})
    assert r.status_code == 409 and r.json()["extra"]["conta"] == "567890"
    ba = _bank(admin, company)
    res = _upload(admin, company, "itau_sgml.ofx")
    ext = res["extratos"][0]
    assert ext["bank_account_id"] == ba["id"] and ext["importadas"] == 6 and ext["duplicadas"] == 0
    res2 = _upload(admin, company, "itau_sgml.ofx")
    assert res2["extratos"][0]["importadas"] == 0 and res2["extratos"][0]["duplicadas"] == 6
    assert len(admin.get(f"/api/companies/{company}/ofx-imports").json()) == 2
    assert len(_txs(admin, company)) == 6


def test_classification_respects_nature(admin, company):
    k = accounts_by_key(admin, company)
    _bank(admin, company)
    _upload(admin, company, "itau_sgml.ofx")
    by_desc = {t["descricao"]: t["sugestao"] for t in _txs(admin, company)}
    energia = by_desc["PAGTO ENEL SP CONTA ENERGIA 01/2026"]
    assert energia["account_id"] == k["despesa_energia"]["id"] and energia["nivel"] == "MEDIA"
    tarifa = by_desc["TARIFA PACOTE DE SERVICOS"]
    assert tarifa["account_id"] == k["despesa_tarifas"]["id"]
    ted = by_desc["TED MESMA TITULARIDADE"]
    assert ted["natureza"] == "TRANSFERENCIA_INTERNA" and ted["account_id"] == k["numerario_transito"]["id"]
    emp = by_desc["CREDITO EMPRESTIMO CAPITAL DE GIRO"]
    assert emp["natureza"] == "EMPRESTIMO" and emp["account_id"] == k["emprestimos_cp"]["id"]
    pix_in = by_desc["PIX RECEBIDO CLIENTE ALFA SERVICOS"]
    assert pix_in["nivel"] == "BAIXA"  # possível receita, nunca automática
    pix_out = by_desc["PIX ENVIADO JOAO DA SILVA ME"]
    assert pix_out["nivel"] == "BAIXA" and pix_out["account_id"] is None
    # Nada é contabilizado sem regra aprovada
    assert all(t["status"] == "PENDENTE" for t in _txs(admin, company))


def test_payroll_payment_settles_provisioned_liability(admin, company):
    k = accounts_by_key(admin, company)
    post_entry(admin, company, "2025-12-31", "Provisão folha dezembro", [
        {"account_id": k["despesa_salarios"]["id"], "debit": "5000"}, {"account_id": k["salarios_pagar"]["id"], "credit": "5000"}])
    from app.models import BankTransaction, TxStatus  # noqa
    from app.services.classifier import Classifier
    from app.db import get_db
    db = next(get_db())
    c = Classifier(db, company)
    tx = BankTransaction(amount=Decimal("-4800"), description="PAGTO SALARIO FUNCIONARIOS", date=date(2026, 1, 5), bank_account_id=0)
    assert c.suggest(tx).account_id == k["salarios_pagar"]["id"]
    tx2 = BankTransaction(amount=Decimal("-9000"), description="PAGTO SALARIO FUNCIONARIOS", date=date(2026, 1, 5), bank_account_id=0)
    c2 = Classifier(db, company)
    assert c2.suggest(tx2).account_id == k["despesa_salarios"]["id"]
    db.close()


def test_approve_learns_and_rule_auto_posts(admin, company):
    k = accounts_by_key(admin, company)
    ba = _bank(admin, company)
    _upload(admin, company, "itau_sgml.ofx")
    pix = next(t for t in _txs(admin, company) if t["descricao"].startswith("PIX ENVIADO"))
    # Usuário corrige e ensina com regra automática
    r = admin.post(f"/api/companies/{company}/bank-transactions/{pix['id']}/approve", json={
        "account_id": k["despesa_servicos_terceiros"]["id"], "criar_regra": True, "regra_automatica": True})
    assert r.status_code == 201, r.text
    entry = admin.get(f"/api/companies/{company}/entries/{r.json()['lancamento_id']}").json()
    assert entry["origem"] == "BANCO" and Decimal(entry["total"]) == Decimal("180.00")
    # Um novo extrato com o mesmo fornecedor é contabilizado automaticamente (ALTA)
    new = ofx("itau_sgml.ofx").replace(b"20260125001", b"20260225001").replace(b"20260125", b"20260225")
    r = admin.post(f"/api/companies/{company}/ofx-imports", files={"file": ("fev.ofx", new)})
    assert r.status_code == 201, r.text
    assert r.json()["extratos"][0]["contabilizadas_automaticamente"] == 1
    auto = next(t for t in _txs(admin, company) if t["data"] == "2026-02-25")
    assert auto["status"] == "CONTABILIZADO" and auto["sugestao"]["nivel"] == "ALTA"
    rules = admin.get(f"/api/companies/{company}/rules").json()
    assert rules[0]["aplicacoes"] == 1


def test_learning_without_rule_gives_medium_confidence(admin, company):
    k = accounts_by_key(admin, company)
    _bank(admin, company)
    _upload(admin, company, "itau_sgml.ofx")
    pix = next(t for t in _txs(admin, company) if t["descricao"].startswith("PIX ENVIADO"))
    admin.post(f"/api/companies/{company}/bank-transactions/{pix['id']}/approve", json={"account_id": k["despesa_honorarios_contabeis"]["id"]})
    new = ofx("itau_sgml.ofx").replace(b"20260125001", b"20260226001").replace(b"20260125", b"20260226")
    admin.post(f"/api/companies/{company}/ofx-imports", files={"file": ("fev.ofx", new)})
    t = next(t for t in _txs(admin, company) if t["data"] == "2026-02-26")
    assert t["status"] == "PENDENTE"
    assert t["sugestao"]["account_id"] == k["despesa_honorarios_contabeis"]["id"] and t["sugestao"]["nivel"] == "MEDIA"


def test_batch_approval_refuses_low_confidence(admin, company):
    _bank(admin, company)
    _upload(admin, company, "itau_sgml.ofx")
    ids = [t["id"] for t in _txs(admin, company)]
    r = admin.post(f"/api/companies/{company}/bank-transactions/approve-suggestions", json={"ids": ids}).json()
    approved = {a["id"] for a in r["aprovadas"]}
    pix_ids = {t["id"] for t in _txs(admin, company) if t["descricao"].startswith("PIX")}
    assert approved and not (approved & pix_ids)
    tb = admin.get(f"/api/companies/{company}/reports/trial-balance?start=2026-01-01&end=2026-01-31").json()
    assert tb["total_debitos"] == tb["total_creditos"]


def test_edit_posted_transaction_reverses_and_reposts(admin, company):
    k = accounts_by_key(admin, company)
    _bank(admin, company)
    _upload(admin, company, "itau_sgml.ofx")
    pix = next(t for t in _txs(admin, company) if t["descricao"].startswith("PIX ENVIADO"))
    r = admin.post(f"/api/companies/{company}/bank-transactions/{pix['id']}/approve", json={"account_id": k["despesa_honorarios_contabeis"]["id"]})
    first = r.json()["lancamento_id"]
    t = next(t for t in _txs(admin, company) if t["id"] == pix["id"])
    assert t["contabilizacao"]["account_id"] == k["despesa_honorarios_contabeis"]["id"] and t["contabilizacao"]["editavel"]
    # Corrige a conta e o histórico: o lançamento anterior é estornado, nunca apagado
    r = admin.post(f"/api/companies/{company}/bank-transactions/{pix['id']}/edit", json={
        "account_id": k["despesa_servicos_terceiros"]["id"], "history": "Serviço de manutenção - João da Silva ME"})
    assert r.status_code == 200, r.text
    old = admin.get(f"/api/companies/{company}/entries/{first}").json()
    assert old["status"] == "ESTORNADO"
    new = admin.get(f"/api/companies/{company}/entries/{r.json()['lancamento_id']}").json()
    assert new["historico"] == "Serviço de manutenção - João da Silva ME" and new["data"] == pix["data"]
    assert Decimal(new["total"]) == Decimal("180.00")
    t = next(t for t in _txs(admin, company) if t["id"] == pix["id"])
    assert t["status"] == "CONTABILIZADO" and t["contabilizacao"]["account_id"] == k["despesa_servicos_terceiros"]["id"]
    # O Diário traz original, estorno e novo lançamento, todos marcados como do extrato bancário
    book = admin.get(f"/api/companies/{company}/reports/journal?start=2026-01-01&end=2026-12-31").json()
    origins = [(e["origem"], e["bancario"]) for e in book if e["id"] in (first, new["id"])]
    assert origins == [("BANCO", True), ("BANCO", True)]
    tb = admin.get(f"/api/companies/{company}/reports/trial-balance?start=2026-01-01&end=2026-01-31").json()
    assert tb["total_debitos"] == tb["total_creditos"]
    # Desfazer: estorna e devolve para pendente
    r = admin.post(f"/api/companies/{company}/bank-transactions/{pix['id']}/undo", json={"reason": "Lançado na conta errada"})
    assert r.status_code == 200, r.text
    t = next(t for t in _txs(admin, company) if t["id"] == pix["id"])
    assert t["status"] == "PENDENTE" and t["contabilizacao"] is None
    r = admin.post(f"/api/companies/{company}/bank-transactions/{pix['id']}/undo", json={"reason": "De novo, por engano"})
    assert r.status_code == 409


def test_edit_blocked_in_closed_period(admin, company):
    k = accounts_by_key(admin, company)
    _bank(admin, company)
    _upload(admin, company, "itau_sgml.ofx")
    pix = next(t for t in _txs(admin, company) if t["descricao"].startswith("PIX ENVIADO"))
    admin.post(f"/api/companies/{company}/bank-transactions/{pix['id']}/approve", json={"account_id": k["despesa_honorarios_contabeis"]["id"]})
    assert admin.post(f"/api/companies/{company}/periods/2026/1/close").status_code == 200
    r = admin.post(f"/api/companies/{company}/bank-transactions/{pix['id']}/edit", json={"account_id": k["despesa_servicos_terceiros"]["id"]})
    assert r.status_code == 409 and "encerrado" in r.json()["detail"]
    t = next(t for t in _txs(admin, company) if t["id"] == pix["id"])
    assert t["contabilizacao"]["account_id"] == k["despesa_honorarios_contabeis"]["id"]


def test_purge_statement_transactions(admin, company):
    """Excluir as movimentações do extrato: estorna os lançamentos gerados, mantém as baixas e permite importar de novo."""
    from tests.test_finance import _party, _title
    c = f"/api/companies/{company}"
    k = accounts_by_key(admin, company)
    ba = _bank(admin, company)
    _upload(admin, company, "itau_sgml.ofx")
    txs = {t["descricao"]: t for t in _txs(admin, company)}
    pix = next(t for d, t in txs.items() if d.startswith("PIX ENVIADO"))
    r = admin.post(f"{c}/bank-transactions/{pix['id']}/approve", json={"account_id": k["despesa_honorarios_contabeis"]["id"]})
    gerado = r.json()["lancamento_id"]
    cli = _party(admin, company, "CLIENTE", "Cliente Alfa")
    t = _title(admin, company, kind="RECEBER", party_id=cli["id"], account_id=k["receita_servicos"]["id"], amount="5000",
               due_date="2026-01-05", description="Serviços de dezembro")[0]
    assert admin.get(f"{c}/titles/{t['id']}").json()["status"] == "QUITADO"  # baixado automaticamente pelo extrato

    prev = admin.get(f"{c}/bank-transactions/purge-preview", params={"bank_account_id": ba["id"]}).json()
    assert prev["movimentacoes"] == 6 and prev["importacoes"] == 1
    assert prev["lancamentos_do_extrato"] == 1 and prev["baixas_e_pagamentos"] == 1

    body = {"bank_account_id": ba["id"], "motivo": "Lançamentos em duplicidade", "confirmacao": "excluir errado"}
    r = admin.post(f"{c}/bank-transactions/purge", json=body)
    assert r.status_code == 422 and "EXCLUIR" in r.json()["detail"]
    assert len(_txs(admin, company)) == 6

    r = admin.post(f"{c}/bank-transactions/purge", json={**body, "confirmacao": "EXCLUIR"})
    assert r.status_code == 200, r.text
    assert r.json() == {"movimentacoes": 6, "importacoes": 1, "lancamentos_estornados": 1, "baixas_mantidas": 1,
                        "conciliacoes_desfeitas": 1}
    assert _txs(admin, company) == [] and admin.get(f"{c}/ofx-imports").json() == []
    assert admin.get(f"{c}/entries/{gerado}").json()["status"] == "ESTORNADO"  # estornado, nunca apagado
    assert admin.get(f"{c}/titles/{t['id']}").json()["status"] == "QUITADO"  # a baixa continua valendo
    assert admin.post(f"{c}/bank-transactions/purge", json={**body, "confirmacao": "EXCLUIR"}).status_code == 409

    # o mesmo extrato pode ser importado de novo; a baixa mantida pode ser conciliada com a movimentação
    assert _upload(admin, company, "itau_sgml.ofx")["extratos"][0]["importadas"] == 6
    rec2 = next(x for x in _txs(admin, company) if x["descricao"] == "PIX RECEBIDO CLIENTE ALFA SERVICOS")
    assert rec2["status"] == "PENDENTE"
    admin.post(f"{c}/bank-accounts/{ba['id']}/reconciliation/auto")
    rec2 = next(x for x in _txs(admin, company) if x["descricao"] == "PIX RECEBIDO CLIENTE ALFA SERVICOS")
    assert rec2["status"] == "CONCILIADO"

    # estornando também as baixas: o título volta a ficar em aberto
    r = admin.post(f"{c}/bank-transactions/purge", json={"motivo": "Refazer tudo", "confirmacao": "EXCLUIR", "estornar_baixas": True})
    assert r.status_code == 200, r.text
    assert r.json()["conciliacoes_desfeitas"] == 1 and r.json()["lancamentos_estornados"] == 0
    assert admin.get(f"{c}/titles/{t['id']}").json()["status"] == "QUITADO"  # conciliação com baixa já existente: a baixa fica


def test_purge_can_reverse_settlements_made_from_statement(admin, company):
    from tests.test_finance import _party, _title
    c = f"/api/companies/{company}"
    k = accounts_by_key(admin, company)
    _bank(admin, company)
    _upload(admin, company, "itau_sgml.ofx")
    cli = _party(admin, company, "CLIENTE", "Cliente Alfa")
    t = _title(admin, company, kind="RECEBER", party_id=cli["id"], account_id=k["receita_servicos"]["id"], amount="5000",
               due_date="2026-01-05")[0]
    assert admin.get(f"{c}/titles/{t['id']}").json()["status"] == "QUITADO"
    r = admin.post(f"{c}/bank-transactions/purge", json={"motivo": "Refazer tudo", "confirmacao": "EXCLUIR", "estornar_baixas": True})
    assert r.status_code == 200, r.text
    assert r.json()["lancamentos_estornados"] == 1 and r.json()["baixas_mantidas"] == 0
    assert admin.get(f"{c}/titles/{t['id']}").json()["status"] == "ABERTO"



def test_statement_settles_open_titles_automatically(admin, company):
    """Movimentação do extrato com o mesmo valor de um título em aberto: baixa automática, sem lançar receita/despesa."""
    from tests.test_finance import _party, _title
    c = f"/api/companies/{company}"
    k = accounts_by_key(admin, company)
    _bank(admin, company)
    alfa = _party(admin, company, "CLIENTE", "Cliente Alfa Serviços", document="11222333000181")
    gama = _party(admin, company, "CLIENTE", "Cliente Gama")
    enel = _party(admin, company, "FORNECEDOR", "Enel Distribuição São Paulo")
    tg = _title(admin, company, kind="RECEBER", party_id=gama["id"], account_id=k["receita_servicos"]["id"], amount="5000",
                due_date="2026-01-06")[0]
    ta = _title(admin, company, kind="RECEBER", party_id=alfa["id"], account_id=k["receita_servicos"]["id"], amount="5000",
                due_date="2026-01-08")[0]
    te = _title(admin, company, kind="PAGAR", party_id=enel["id"], account_id=k["despesa_servicos_terceiros"]["id"],
                amount="350.45", due_date="2026-01-12")[0]
    res = _upload(admin, company, "itau_sgml.ofx")
    assert res["extratos"][0]["titulos_baixados"] == 2
    # dois títulos de 5.000: o nome do cliente na descrição do extrato decide
    assert admin.get(f"{c}/titles/{ta['id']}").json()["status"] == "QUITADO"
    assert admin.get(f"{c}/titles/{tg['id']}").json()["status"] == "ABERTO"
    assert admin.get(f"{c}/titles/{te['id']}").json()["status"] == "QUITADO"
    txs = {t["descricao"]: t for t in _txs(admin, company)}
    rec = txs["PIX RECEBIDO CLIENTE ALFA SERVICOS"]
    assert rec["status"] == "CONTABILIZADO" and rec["contabilizacao"]["origem"] == "FINANCEIRO"

    lst = admin.get(f"{c}/titles", params={"kind": "RECEBER", "status": "QUITADO"}).json()
    assert lst["contagem"]["QUITADO"] == 1 and lst["contagem"]["EM_ABERTO"] == 1
    assert lst["itens"][0]["ultima_baixa"] == {"data": "2026-01-05", "pelo_extrato": True}

    # movimentação já classificada como despesa e título lançado depois: só com "incluir classificadas"
    pix = txs["PIX ENVIADO JOAO DA SILVA ME"]
    gerado = admin.post(f"{c}/bank-transactions/{pix['id']}/approve", json={"account_id": k["despesa_honorarios_contabeis"]["id"]}).json()["lancamento_id"]
    joao = _party(admin, company, "FORNECEDOR", "João da Silva ME")
    tj = _title(admin, company, kind="PAGAR", party_id=joao["id"], account_id=k["despesa_honorarios_contabeis"]["id"],
                amount="180.00", due_date="2026-01-25")[0]
    assert admin.get(f"{c}/titles/{tj['id']}").json()["status"] == "ABERTO"
    r = admin.post(f"{c}/titles/auto-settle", json={"incluir_classificadas": True}).json()
    assert r == {"baixados": 1, "substituidos": 1, "recebimentos": 0, "pagamentos": 1}
    assert admin.get(f"{c}/titles/{tj['id']}").json()["status"] == "QUITADO"
    assert admin.get(f"{c}/entries/{gerado}").json()["status"] == "ESTORNADO"  # a despesa não fica em dobro
