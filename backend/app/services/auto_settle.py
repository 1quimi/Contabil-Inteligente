"""Baixa automática de títulos (contas a pagar e a receber) pelas movimentações do extrato.

Uma movimentação do extrato é casada com um título em aberto quando o sentido é o mesmo (entrada = a receber,
saída = a pagar), o valor é exatamente o saldo em aberto e o vencimento está a até 60 dias da data do extrato.
Havendo mais de um título possível, desempata pelo nome ou CPF/CNPJ do cliente/fornecedor na descrição do extrato
e, depois, pelo vencimento mais próximo; se ainda houver empate, a movimentação fica para o usuário escolher.

A baixa usa a data e a conta bancária do extrato e concilia a movimentação, então o valor não é lançado duas vezes
(uma pela classificação do extrato e outra pelo título).
"""
from __future__ import annotations

import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    BankTransaction,
    EntryOrigin,
    EntryStatus,
    JournalEntry,
    Party,
    Title,
    TitleKind,
    TitleStatus,
    TxStatus,
    User,
)
from app.services import finance
from app.services.common import DomainError, audit, only_digits
from app.services.ledger import reverse_entry

STOP = {"LTDA", "EIRELI", "SERVICOS", "SERVICO", "COMERCIO", "INDUSTRIA", "EMPRESA", "BRASIL", "DE", "DA", "DO", "DAS",
        "DOS", "E", "ME", "EPP", "SA", "S/A", "CIA", "FUNDACAO", "ASSOCIACAO", "SOCIEDADE", "GRUPO", "NACIONAL",
        "CLIENTE", "FORNECEDOR", "PAGAMENTO", "PAGTO", "RECEBIDO", "ENVIADO", "TRANSFERENCIA"}
REPLACED = "Substituído pela baixa do título correspondente (baixa automática pelo extrato)"


def _norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9 ]+", " ", s.upper())


def _party_score(desc: str, party: Party) -> int:
    """Quanto a descrição do extrato aponta para o cliente/fornecedor: CPF/CNPJ vale mais que palavras do nome."""
    doc = only_digits(party.document or "")
    digits = only_digits(desc)
    if doc and (doc in digits or (len(doc) == 14 and doc[:8] in digits)):
        return 100
    text = f" {_norm(desc)} "
    return sum(1 for w in {w for w in _norm(party.name).split() if len(w) >= 3 and w not in STOP} if f" {w} " in text)


def best_title(db: Session, company_id: int, tx: BankTransaction) -> tuple[Title | None, str | None]:
    """O título que corresponde à movimentação, ou (None, motivo) quando não há um único candidato."""
    cands = finance.title_candidates(db, company_id, tx)
    if not cands:
        return None, None
    if len(cands) == 1:
        return cands[0], None
    scores = {t.id: _party_score(tx.description, db.get(Party, t.party_id)) for t in cands}
    top = max(scores.values())
    pool = [t for t in cands if scores[t.id] == top]
    if len(pool) == 1:
        return pool[0], None
    dist = sorted(pool, key=lambda t: abs((t.due_date - tx.date).days))
    if abs((dist[0].due_date - tx.date).days) < abs((dist[1].due_date - tx.date).days):
        return dist[0], None
    return None, f"{len(pool)} títulos em aberto com o mesmo valor; escolha qual baixar."


def _classified_entry(db: Session, tx: BankTransaction) -> JournalEntry | None:
    """Lançamento gerado pela classificação do extrato (não por baixa de título ou folha)."""
    if tx.status != TxStatus.CONTABILIZADO or not tx.journal_entry_id:
        return None
    e = db.get(JournalEntry, tx.journal_entry_id)
    return e if e is not None and e.origin == EntryOrigin.BANCO and e.status == EntryStatus.CONTABILIZADO else None


def settle_from_statement(db: Session, company_id: int, user: User, tx: BankTransaction,
                          include_classified: bool = False) -> Title | None:
    """Baixa o título correspondente à movimentação, se houver um só. Erros não interrompem (a movimentação fica)."""
    if tx.possible_duplicate_of_id or tx.status not in (TxStatus.PENDENTE, TxStatus.CONTABILIZADO):
        return None
    entry = _classified_entry(db, tx) if include_classified else None
    if tx.status != TxStatus.PENDENTE and entry is None:
        return None
    title, _ = best_title(db, company_id, tx)
    if title is None:
        return None
    sp = db.begin_nested()
    try:
        if entry is not None:  # a movimentação já virou receita/despesa: estorna e troca pela baixa do título
            reverse_entry(db, company_id, entry.id, user, REPLACED, reversal_date=entry.date)
            db.refresh(tx)
        finance.settle(db, company_id, user, title.id, tx.date, abs(tx.amount), bank_transaction_id=tx.id)
        sp.commit()
    except DomainError:
        sp.rollback()
        db.refresh(tx)
        return None
    return title


def run(db: Session, company_id: int, user: User, bank_account_id: int | None = None,
        include_classified: bool = False, tx_ids: list[int] | None = None) -> dict:
    statuses = [TxStatus.PENDENTE, TxStatus.CONTABILIZADO] if include_classified else [TxStatus.PENDENTE]
    stmt = select(BankTransaction).where(BankTransaction.company_id == company_id, BankTransaction.status.in_(statuses),
                                         BankTransaction.possible_duplicate_of_id.is_(None))
    if bank_account_id:
        stmt = stmt.where(BankTransaction.bank_account_id == bank_account_id)
    if tx_ids is not None:
        if not tx_ids:
            return {"baixados": 0, "substituidos": 0, "recebimentos": 0, "pagamentos": 0}
        stmt = stmt.where(BankTransaction.id.in_(tx_ids))
    has_open = db.scalar(select(Title.id).where(Title.company_id == company_id,
                                                Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL])).limit(1))
    res = {"baixados": 0, "substituidos": 0, "recebimentos": 0, "pagamentos": 0}
    if not has_open:
        return res
    for tx in db.scalars(stmt.order_by(BankTransaction.date, BankTransaction.id)).all():
        was_classified = tx.status == TxStatus.CONTABILIZADO
        t = settle_from_statement(db, company_id, user, tx, include_classified)
        if t is None:
            continue
        res["baixados"] += 1
        res["substituidos"] += int(was_classified)
        res["recebimentos" if t.kind == TitleKind.RECEBER else "pagamentos"] += 1
    if res["baixados"]:
        audit(db, user, "titulos.baixa_automatica_extrato", "company", company_id, company_id=company_id,
              after={**res, "conta_bancaria": bank_account_id or "todas", "incluir_classificadas": include_classified})
    db.flush()
    return res
