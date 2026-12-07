"""Expurgo de pares lançamento + estorno.

Um lançamento estornado e o seu estorno somam zero em todas as contas. Apagar o par não muda nenhum saldo; só limpa o
Diário, o Razão e a lista de lançamentos. Regras:
- só pares em que os dois lançamentos estão em período aberto (o que foi encerrado não muda);
- lançamentos de encerramento do exercício não entram;
- um par ligado a uma transferência bancária ou a uma baixa ainda ativa fica como está;
- cada par apagado fica registrado na auditoria com o conteúdo completo (data, histórico, contas e valores);
- a numeração nunca é reaproveitada (companies.last_purged_entry_number).
O PostgreSQL só aceita a exclusão dentro desta função (ci.expurgo_estornos ligado na transação) e só para pares assim.
"""
from datetime import date

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AccountingPeriod,
    BankTransaction,
    BankTransfer,
    Company,
    EntryOrigin,
    EntryStatus,
    JournalEntry,
    JournalLine,
    NfseDocument,
    PayrollRun,
    PeriodStatus,
    Reconciliation,
    Settlement,
    SettlementStatus,
    Title,
    TxStatus,
    User,
)
from app.services.common import DomainError, audit

CONFIRMATION = "APAGAR"


def _pairs(db: Session, company_id: int, start: date | None, end: date | None) -> list[tuple[JournalEntry, JournalEntry]]:
    stmt = select(JournalEntry).where(
        JournalEntry.company_id == company_id, JournalEntry.status == EntryStatus.ESTORNADO,
        JournalEntry.reversed_by_id.is_not(None), JournalEntry.origin != EntryOrigin.ENCERRAMENTO,
    ).options(selectinload(JournalEntry.lines).selectinload(JournalLine.account))
    if start:
        stmt = stmt.where(JournalEntry.date >= start)
    if end:
        stmt = stmt.where(JournalEntry.date <= end)
    originals = list(db.scalars(stmt.order_by(JournalEntry.date, JournalEntry.number)))
    revs = {r.id: r for r in db.scalars(select(JournalEntry).where(
        JournalEntry.id.in_([o.reversed_by_id for o in originals] or [0]))
        .options(selectinload(JournalEntry.lines).selectinload(JournalLine.account)))}
    return [(o, revs[o.reversed_by_id]) for o in originals if o.reversed_by_id in revs]


def _classify(db: Session, company_id: int, pairs) -> tuple[list, dict[str, int], dict[int, str]]:
    """Separa os pares que podem ser apagados dos que ficam, com o motivo de cada um."""
    closed = {(p.year, p.month) for p in db.scalars(select(AccountingPeriod).where(
        AccountingPeriod.company_id == company_id, AccountingPeriod.status == PeriodStatus.ENCERRADO))}
    ids = [e.id for pair in pairs for e in pair] or [0]
    transfers = set(db.scalars(select(BankTransfer.journal_entry_id).where(BankTransfer.journal_entry_id.in_(ids))))
    active = set(db.scalars(select(Settlement.journal_entry_id).where(
        Settlement.journal_entry_id.in_(ids), Settlement.status == SettlementStatus.ATIVA)))
    ok, blocked, why = [], {}, {}
    for o, r in pairs:
        reason = None
        if (o.date.year, o.date.month) in closed or (r.date.year, r.date.month) in closed:
            reason = "período encerrado"
        elif o.id in transfers or r.id in transfers:
            reason = "transferência entre contas"
        elif o.id in active or r.id in active:
            reason = "baixa ainda ativa"
        if reason:
            blocked[reason] = blocked.get(reason, 0) + 1
            why[o.id] = reason
        else:
            ok.append((o, r))
    return ok, blocked, why


def preview(db: Session, company_id: int, start: date | None, end: date | None) -> dict:
    pairs = _pairs(db, company_id, start, end)
    ok, blocked, _ = _classify(db, company_id, pairs)
    return {"pares": len(ok), "lancamentos": 2 * len(ok), "bloqueados": sum(blocked.values()),
            "motivos_bloqueio": blocked, "confirmacao": CONFIRMATION}


def _snapshot(e: JournalEntry) -> dict:
    return {"id": e.id, "numero": e.number, "data": str(e.date), "historico": e.history, "documento": e.document,
            "origem": e.origin.value, "total": str(e.total), "criado_em": str(e.created_at),
            "partidas": [{"conta": l.account.code, "nome": l.account.name, "debito": str(l.debit), "credito": str(l.credit),
                          "centro_custo_id": l.cost_center_id, "historico": l.history} for l in e.lines]}


def purge(db: Session, company_id: int, user: User, start: date | None, end: date | None, reason: str,
          confirmation: str) -> dict:
    if (confirmation or "").strip().upper() != CONFIRMATION:
        raise DomainError(f"Para confirmar, digite {CONFIRMATION}.")
    if not reason or len(reason.strip()) < 5:
        raise DomainError("Informe o motivo.")
    company = db.scalar(select(Company).where(Company.id == company_id).with_for_update())
    pairs = _pairs(db, company_id, start, end)
    ok, blocked, _ = _classify(db, company_id, pairs)
    if not ok:
        raise DomainError("Não há estornos para apagar com esses filtros." + (
            f" {sum(blocked.values())} par(es) ficam por estarem ligados a período encerrado, transferência ou baixa ativa."
            if blocked else ""), status_code=409)

    entry_ids = [e.id for pair in ok for e in pair]
    line_ids = [l.id for pair in ok for e in pair for l in e.lines]
    for o, r in ok:
        audit(db, user, "lancamento.apagar_estorno", "journal_entry", o.id, company_id=company_id,
              before={"lancamento": _snapshot(o), "estorno": _snapshot(r)}, after={"motivo": reason.strip()})
    top = max(e.number for pair in ok for e in pair)

    def chunks(xs):
        return [xs[i:i + 500] for i in range(0, len(xs), 500)]

    # Conciliações das partidas: a movimentação do extrato volta para classificar.
    tx_ids: set[int] = set()
    for chunk in chunks(line_ids):
        recs = list(db.execute(select(Reconciliation.id, Reconciliation.bank_transaction_id)
                               .where(Reconciliation.journal_line_id.in_(chunk))))
        if recs:
            db.execute(delete(Reconciliation).where(Reconciliation.id.in_([x[0] for x in recs])))
            tx_ids |= {x[1] for x in recs}
    for chunk in chunks(list(tx_ids)):
        db.execute(update(BankTransaction).where(
            BankTransaction.id.in_(chunk), BankTransaction.status.in_([TxStatus.CONTABILIZADO, TxStatus.CONCILIADO]))
            .values(status=TxStatus.PENDENTE).execution_options(synchronize_session=False))
    # Os vínculos com os lançamentos apagados são desfeitos; baixas já estornadas (canceladas) saem junto.
    for chunk in chunks(entry_ids):
        db.execute(update(BankTransaction).where(
            BankTransaction.journal_entry_id.in_(chunk),
            BankTransaction.status.in_([TxStatus.CONTABILIZADO, TxStatus.CONCILIADO]))
            .values(status=TxStatus.PENDENTE).execution_options(synchronize_session=False))
        db.execute(update(BankTransaction).where(BankTransaction.journal_entry_id.in_(chunk))
                   .values(journal_entry_id=None).execution_options(synchronize_session=False))
        db.execute(update(Title).where(Title.accrual_entry_id.in_(chunk)).values(accrual_entry_id=None)
                   .execution_options(synchronize_session=False))
        db.execute(delete(Settlement).where(Settlement.journal_entry_id.in_(chunk),
                                            Settlement.status == SettlementStatus.ESTORNADA)
                   .execution_options(synchronize_session=False))
        db.execute(update(PayrollRun).where(PayrollRun.journal_entry_id.in_(chunk)).values(journal_entry_id=None)
                   .execution_options(synchronize_session=False))
        db.execute(update(NfseDocument).where(NfseDocument.entry_id.in_(chunk)).values(entry_id=None)
                   .execution_options(synchronize_session=False))

    db.flush()
    db.execute(text("SELECT set_config('ci.expurgo_estornos', 'on', true)"))
    try:
        for chunk in chunks(entry_ids):
            db.execute(delete(JournalLine).where(JournalLine.entry_id.in_(chunk)).execution_options(synchronize_session=False))
            # Os dois lados do par se referenciam; no mesmo comando a chave estrangeira só é conferida no fim.
            db.execute(delete(JournalEntry).where(JournalEntry.id.in_(chunk)).execution_options(synchronize_session=False))
    finally:
        db.execute(text("SELECT set_config('ci.expurgo_estornos', 'off', true)"))
    company.last_purged_entry_number = max(company.last_purged_entry_number or 0, top)
    audit(db, user, "lancamentos.apagar_estornos", "company", company_id, company_id=company_id,
          after={"pares": len(ok), "lancamentos": len(entry_ids), "inicio": str(start or ""), "fim": str(end or ""),
                 "ficaram": sum(blocked.values()), "motivo": reason.strip()})
    db.flush()
    db.expire_all()
    return {"pares": len(ok), "lancamentos": len(entry_ids), "bloqueados": sum(blocked.values()),
            "motivos_bloqueio": blocked}
