"""Conciliação bancária: extrato importado x lançamentos contábeis da conta do banco."""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    BankAccount,
    BankTransaction,
    Confidence,
    EntryOrigin,
    EntryStatus,
    JournalEntry,
    JournalLine,
    OfxImport,
    Reconciliation,
    ReconMethod,
    TxStatus,
    User,
)
from app.services.common import DomainError, audit, money
from app.services.ledger import account_balance

WINDOW = timedelta(days=3)


def _signed(line: JournalLine) -> Decimal:
    return money(line.debit - line.credit)


def unreconciled_lines(db: Session, ba: BankAccount, start: date | None = None, end: date | None = None) -> list[JournalLine]:
    reconciled = select(Reconciliation.journal_line_id)
    q = (
        select(JournalLine)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalLine.company_id == ba.company_id,
            JournalLine.account_id == ba.ledger_account_id,
            JournalEntry.status == EntryStatus.CONTABILIZADO,
            JournalEntry.origin != EntryOrigin.ESTORNO,
            JournalLine.id.not_in(reconciled),
        )
        .order_by(JournalEntry.date, JournalLine.id)
    )
    if start:
        q = q.where(JournalEntry.date >= start)
    if end:
        q = q.where(JournalEntry.date <= end)
    return list(db.scalars(q))


def auto_reconcile(db: Session, company_id: int, bank_account_id: int, user: User) -> int:
    """Concilia apenas correspondências seguras: mesmo valor, data em até 3 dias e candidato único nos dois sentidos."""
    ba = db.get(BankAccount, bank_account_id)
    if ba is None or ba.company_id != company_id:
        raise DomainError("Conta bancária não encontrada.", status_code=404)
    txs = list(db.scalars(select(BankTransaction).where(
        BankTransaction.bank_account_id == ba.id, BankTransaction.status == TxStatus.PENDENTE)))
    lines = unreconciled_lines(db, ba)
    entry_dates = {l.id: l.entry.date for l in lines}
    tx_cands: dict[int, list[JournalLine]] = {}
    line_cands: dict[int, list[BankTransaction]] = {}
    for tx in txs:
        for l in lines:
            if _signed(l) == money(tx.amount) and abs((entry_dates[l.id] - tx.date).days) <= WINDOW.days:
                tx_cands.setdefault(tx.id, []).append(l)
                line_cands.setdefault(l.id, []).append(tx)
    n = 0
    for tx in txs:
        c = tx_cands.get(tx.id, [])
        if len(c) == 1 and len(line_cands[c[0].id]) == 1:
            db.add(Reconciliation(company_id=company_id, bank_transaction_id=tx.id, journal_line_id=c[0].id,
                                  method=ReconMethod.AUTOMATICO, created_by=user.id))
            tx.status = TxStatus.CONCILIADO
            n += 1
    if n:
        audit(db, user, "conciliacao.automatica", "bank_account", ba.id, company_id=company_id, after={"conciliadas": n})
    db.flush()
    return n


def reconcile_manual(db: Session, company_id: int, tx_id: int, line_id: int, user: User, note: str | None = None) -> Reconciliation:
    tx = db.get(BankTransaction, tx_id)
    line = db.get(JournalLine, line_id)
    if tx is None or tx.company_id != company_id or line is None or line.company_id != company_id:
        raise DomainError("Movimentação ou lançamento não encontrado.", status_code=404)
    if tx.status != TxStatus.PENDENTE:
        raise DomainError("A movimentação não está pendente.", status_code=409)
    ba = db.get(BankAccount, tx.bank_account_id)
    if line.account_id != ba.ledger_account_id:
        raise DomainError("O lançamento não movimenta a conta contábil deste banco.")
    if line.entry.status != EntryStatus.CONTABILIZADO or line.entry.origin == EntryOrigin.ESTORNO:
        raise DomainError("Lançamento estornado não pode ser conciliado.")
    if db.scalar(select(Reconciliation.id).where(Reconciliation.journal_line_id == line.id)):
        raise DomainError("Este lançamento já está conciliado com outra movimentação.", status_code=409)
    if _signed(line) != money(tx.amount):
        raise DomainError(
            f"Divergência de valor: extrato R$ {money(tx.amount)} x contabilidade R$ {_signed(line)}. "
            "Corrija o lançamento por estorno e novo lançamento antes de conciliar.",
            code="divergencia_valor",
        )
    rec = Reconciliation(company_id=company_id, bank_transaction_id=tx.id, journal_line_id=line.id,
                         method=ReconMethod.MANUAL, note=note, created_by=user.id)
    db.add(rec)
    tx.status = TxStatus.CONCILIADO
    db.flush()
    audit(db, user, "conciliacao.manual", "bank_transaction", tx.id, company_id=company_id, after={"linha": line.id})
    return rec


def unreconcile(db: Session, company_id: int, tx_id: int, user: User) -> None:
    tx = db.get(BankTransaction, tx_id)
    if tx is None or tx.company_id != company_id:
        raise DomainError("Movimentação não encontrada.", status_code=404)
    rec = db.scalar(select(Reconciliation).where(Reconciliation.bank_transaction_id == tx.id))
    if rec is not None and rec.method == ReconMethod.GERADO:
        raise DomainError("O lançamento foi gerado a partir desta movimentação; para desfazer, estorne o lançamento.")
    if rec is None or tx.status != TxStatus.CONCILIADO:
        raise DomainError("A movimentação não está conciliada.", status_code=409)
    db.delete(rec)
    tx.status = TxStatus.PENDENTE
    audit(db, user, "conciliacao.desfazer", "bank_transaction", tx.id, company_id=company_id)
    db.flush()


def summary(db: Session, company_id: int, bank_account_id: int, start: date | None, end: date | None) -> dict:
    ba = db.get(BankAccount, bank_account_id)
    if ba is None or ba.company_id != company_id:
        raise DomainError("Conta bancária não encontrada.", status_code=404)
    q = select(BankTransaction).where(BankTransaction.bank_account_id == ba.id)
    if start:
        q = q.where(BankTransaction.date >= start)
    if end:
        q = q.where(BankTransaction.date <= end)
    txs = list(db.scalars(q.order_by(BankTransaction.date, BankTransaction.id)))
    pending = [t for t in txs if t.status == TxStatus.PENDENTE]
    lines = unreconciled_lines(db, ba, start - WINDOW if start else None, end + WINDOW if end else None)
    divergences = []
    for t in pending:
        for l in lines:
            diff = _signed(l) - money(t.amount)
            same_sign = (_signed(l) > 0) == (t.amount > 0)
            if diff != 0 and same_sign and abs((l.entry.date - t.date).days) <= WINDOW.days \
                    and abs(diff) <= abs(money(t.amount)) * Decimal("0.05"):
                divergences.append({"transaction_id": t.id, "line_id": l.id, "entry_number": l.entry.number,
                                    "extrato": money(t.amount), "contabil": _signed(l), "diferenca": diff})
    last_import = db.scalar(select(OfxImport).where(
        OfxImport.bank_account_id == ba.id, OfxImport.ledger_balance.is_not(None))
        .order_by(OfxImport.ledger_balance_date.desc(), OfxImport.id.desc()).limit(1))
    balance = None
    if last_import and last_import.ledger_balance_date:
        ledger = account_balance(db, company_id, ba.ledger_account_id, last_import.ledger_balance_date)
        balance = {"data": last_import.ledger_balance_date, "saldo_banco": last_import.ledger_balance,
                   "saldo_contabil": ledger, "diferenca": money(last_import.ledger_balance - ledger)}
    return {
        "conciliados": sum(1 for t in txs if t.status in (TxStatus.CONCILIADO, TxStatus.CONTABILIZADO)),
        "pendentes": len(pending),
        "ignorados": sum(1 for t in txs if t.status == TxStatus.IGNORADO),
        "possiveis_duplicados": [t.id for t in txs if t.possible_duplicate_of_id and t.status == TxStatus.PENDENTE],
        "nao_identificados": [t.id for t in pending if t.confidence_level in (None, Confidence.BAIXA)],
        "lancamentos_sem_extrato": [
            {"line_id": l.id, "entry_id": l.entry_id, "entry_number": l.entry.number, "data": l.entry.date,
             "historico": l.entry.history, "valor": _signed(l)} for l in lines
            if (not start or l.entry.date >= start) and (not end or l.entry.date <= end)
        ],
        "divergencias": divergences,
        "saldo": balance,
    }
