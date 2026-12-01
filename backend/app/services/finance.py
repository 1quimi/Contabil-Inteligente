"""Gestão financeira integrada à contabilidade: títulos, baixas, transferências e fluxo de caixa."""
import uuid
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Account,
    AccountType,
    BankAccount,
    BankTransaction,
    BankTransfer,
    EntryOrigin,
    JournalEntry,
    JournalLine,
    Party,
    PartyKind,
    Reconciliation,
    ReconMethod,
    Settlement,
    SettlementStatus,
    Title,
    TitleKind,
    TitleStatus,
    TxStatus,
    User,
)
from app.services.common import DomainError, audit, money, snapshot
from app.services.ledger import LineInput, create_entry, reverse_entry

ZERO = Decimal("0.00")


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, monthrange(y, m)[1]))


def _key_account(db: Session, company_id: int, key: str, label: str) -> Account:
    a = db.scalar(select(Account).where(Account.company_id == company_id, Account.system_key == key))
    if a is None or not a.is_analytic or not a.is_active:
        raise DomainError(f"Vincule a função '{key}' ({label}) a uma conta analítica ativa no plano de contas.", code="conta_sistema_ausente")
    return a


def control_account(db: Session, company_id: int, kind: TitleKind) -> Account:
    return _key_account(db, company_id, "fornecedores", "Fornecedores") if kind == TitleKind.PAGAR \
        else _key_account(db, company_id, "clientes", "Clientes")


# ------------------------------------------------------------------ títulos

@dataclass
class TitleInput:
    kind: TitleKind
    party_id: int
    description: str
    amount: Decimal
    issue_date: date
    competence_date: date
    due_date: date
    account_id: int
    cost_center_id: int | None = None
    document_number: str | None = None
    installments: int = 1  # parcelamento: divide o valor
    recurrence: int = 1  # recorrência mensal: repete o valor
    late_fee_pct: Decimal = Decimal("0")
    monthly_interest_pct: Decimal = Decimal("0")
    accrue: bool = True  # contabilizar pelo regime de competência


def create_titles(db: Session, company_id: int, user: User, t: TitleInput) -> list[Title]:
    amount = money(t.amount)
    if amount <= 0:
        raise DomainError("O valor do título deve ser maior que zero.")
    if t.installments > 1 and t.recurrence > 1:
        raise DomainError("Use parcelamento ou recorrência, não os dois ao mesmo tempo.")
    if not 1 <= t.installments <= 120 or not 1 <= t.recurrence <= 120:
        raise DomainError("Parcelas/recorrências devem estar entre 1 e 120.")
    party = db.get(Party, t.party_id)
    if party is None or party.company_id != company_id or not party.is_active:
        raise DomainError("Cliente/fornecedor não encontrado.")
    wanted = PartyKind.FORNECEDOR if t.kind == TitleKind.PAGAR else PartyKind.CLIENTE
    if party.kind not in (wanted, PartyKind.AMBOS):
        raise DomainError(f"O cadastro selecionado não é {'fornecedor' if t.kind == TitleKind.PAGAR else 'cliente'}.")
    acc = db.get(Account, t.account_id)
    if acc is None or acc.company_id != company_id or not acc.is_analytic or not acc.is_active:
        raise DomainError("Conta contábil da operação inválida (precisa ser analítica e ativa).")
    if t.kind == TitleKind.PAGAR and acc.type == AccountType.RECEITA or t.kind == TitleKind.RECEBER and acc.type == AccountType.DESPESA:
        raise DomainError("A conta escolhida não é compatível com o tipo do título.")
    if t.due_date < t.issue_date:
        raise DomainError("O vencimento não pode ser anterior à emissão.")
    ctrl = control_account(db, company_id, t.kind) if t.accrue else None

    n = max(t.installments, t.recurrence)
    if t.installments > 1:
        base = money(amount / n)
        values = [base] * (n - 1) + [amount - base * (n - 1)]
    else:
        values = [amount] * n
    group = uuid.uuid4().hex if n > 1 else None
    created = []
    for i, v in enumerate(values):
        due = add_months(t.due_date, i)
        comp = add_months(t.competence_date, i) if t.recurrence > 1 else t.competence_date
        title = Title(
            company_id=company_id, kind=t.kind, party_id=party.id,
            description=t.description.strip() + (f" ({i + 1}/{n})" if n > 1 else ""),
            document_number=t.document_number, issue_date=t.issue_date, competence_date=comp, due_date=due,
            amount=v, paid_principal=ZERO, account_id=acc.id, cost_center_id=t.cost_center_id,
            installment=i + 1, installments=n, group_key=group, late_fee_pct=t.late_fee_pct,
            monthly_interest_pct=t.monthly_interest_pct, status=TitleStatus.ABERTO, created_by=user.id,
        )
        db.add(title)
        db.flush()
        if ctrl:
            hist = f"{'Despesa' if t.kind == TitleKind.PAGAR else 'Receita'} a {'pagar' if t.kind == TitleKind.PAGAR else 'receber'}: {title.description} - {party.name}"
            if t.kind == TitleKind.PAGAR:
                lines = [LineInput(account_id=acc.id, debit=v, cost_center_id=t.cost_center_id), LineInput(account_id=ctrl.id, credit=v)]
            else:
                lines = [LineInput(account_id=ctrl.id, debit=v), LineInput(account_id=acc.id, credit=v, cost_center_id=t.cost_center_id)]
            e = create_entry(db, company_id, user, comp, hist, lines, origin=EntryOrigin.FINANCEIRO, document=t.document_number)
            title.accrual_entry_id = e.id
        audit(db, user, "titulo.criar", "title", title.id, company_id=company_id, after=snapshot(title))
        created.append(title)
    db.flush()
    return created


def suggested_charges(title: Title, pay_date: date) -> dict:
    """Multa e juros sugeridos pelo atraso (juros simples pro rata dia sobre o saldo em aberto)."""
    days = (pay_date - title.due_date).days
    open_amt = title.open_amount
    if days <= 0 or open_amt <= 0:
        return {"dias_atraso": max(days, 0), "multa": ZERO, "juros": ZERO}
    fine = money(open_amt * title.late_fee_pct / 100)
    interest = money(open_amt * title.monthly_interest_pct / 100 / 30 * days)
    return {"dias_atraso": days, "multa": fine, "juros": interest}


def settle(db: Session, company_id: int, user: User, title_id: int, pay_date: date, principal: Decimal,
           interest: Decimal = ZERO, fine: Decimal = ZERO, discount: Decimal = ZERO,
           bank_account_id: int | None = None, bank_transaction_id: int | None = None) -> Settlement:
    title = db.scalar(select(Title).where(Title.id == title_id, Title.company_id == company_id).with_for_update())
    if title is None:
        raise DomainError("Título não encontrado.", status_code=404)
    if title.status in (TitleStatus.QUITADO, TitleStatus.CANCELADO):
        raise DomainError("Título já quitado ou cancelado.", status_code=409)
    principal, interest, fine, discount = money(principal), money(interest), money(fine), money(discount)
    if principal <= 0 or principal > title.open_amount:
        raise DomainError(f"O valor principal deve estar entre R$ 0,01 e o saldo em aberto (R$ {title.open_amount}).")
    if min(interest, fine, discount) < 0:
        raise DomainError("Juros, multa e desconto não podem ser negativos.")
    total = principal + interest + fine - discount
    if total <= 0:
        raise DomainError("O valor pago deve ser maior que zero.")

    tx = None
    if bank_transaction_id:
        tx = db.get(BankTransaction, bank_transaction_id)
        if tx is None or tx.company_id != company_id:
            raise DomainError("Movimentação bancária não encontrada.", status_code=404)
        if tx.status != TxStatus.PENDENTE:
            raise DomainError("A movimentação bancária já foi tratada.", status_code=409)
        expected_sign = -1 if title.kind == TitleKind.PAGAR else 1
        if (tx.amount > 0) != (expected_sign > 0) or abs(tx.amount) != total:
            raise DomainError(f"O total da baixa (R$ {total}) deve ser igual ao valor da movimentação (R$ {abs(tx.amount)}) e no mesmo sentido.")
        bank_account_id = tx.bank_account_id
        pay_date = tx.date
    if not bank_account_id:
        cash = _key_account(db, company_id, "caixa", "Caixa")
        ba = None
    else:
        ba = db.get(BankAccount, bank_account_id)
        if ba is None or ba.company_id != company_id:
            raise DomainError("Conta bancária não encontrada.")
        cash = db.get(Account, ba.ledger_account_id)

    party = db.get(Party, title.party_id)
    accrued = title.accrual_entry_id is not None
    principal_acc = control_account(db, company_id, title.kind).id if accrued else title.account_id
    cc = None if accrued else title.cost_center_id
    lines: list[LineInput] = []
    if title.kind == TitleKind.PAGAR:
        lines.append(LineInput(account_id=principal_acc, debit=principal, cost_center_id=cc))
        if interest:
            lines.append(LineInput(account_id=_key_account(db, company_id, "despesa_juros", "Juros passivos").id, debit=interest))
        if fine:
            lines.append(LineInput(account_id=_key_account(db, company_id, "despesa_multas", "Multas por atraso").id, debit=fine))
        lines.append(LineInput(account_id=cash.id, credit=total))
        if discount:
            lines.append(LineInput(account_id=_key_account(db, company_id, "descontos_obtidos", "Descontos obtidos").id, credit=discount))
        verb = "Pagamento"
    else:
        lines.append(LineInput(account_id=cash.id, debit=total))
        if discount:
            lines.append(LineInput(account_id=_key_account(db, company_id, "descontos_concedidos", "Descontos concedidos").id, debit=discount))
        lines.append(LineInput(account_id=principal_acc, credit=principal, cost_center_id=cc))
        if interest + fine:
            lines.append(LineInput(account_id=_key_account(db, company_id, "juros_recebidos", "Juros recebidos").id, credit=interest + fine))
        verb = "Recebimento"
    entry = create_entry(db, company_id, user, pay_date, f"{verb}: {title.description} - {party.name}", lines,
                         origin=EntryOrigin.FINANCEIRO, document=title.document_number)
    s = Settlement(company_id=company_id, title_id=title.id, date=pay_date, principal=principal, interest=interest, fine=fine,
                   discount=discount, total=total, bank_account_id=bank_account_id, cash_account_id=cash.id,
                   bank_transaction_id=tx.id if tx else None, journal_entry_id=entry.id, status=SettlementStatus.ATIVA,
                   created_by=user.id)
    db.add(s)
    title.paid_principal += principal
    title.status = TitleStatus.QUITADO if title.open_amount == 0 else TitleStatus.PARCIAL
    if tx:
        line = next(l for l in entry.lines if l.account_id == cash.id)
        db.add(Reconciliation(company_id=company_id, bank_transaction_id=tx.id, journal_line_id=line.id,
                              method=ReconMethod.GERADO, created_by=user.id, note=f"Baixa do título {title.id}"))
        tx.status = TxStatus.CONTABILIZADO
        tx.journal_entry_id = entry.id
    db.flush()
    audit(db, user, "titulo.baixar", "title", title.id, company_id=company_id,
          after={"baixa": s.id, "principal": principal, "juros": interest, "multa": fine, "desconto": discount, "total": total,
                 "lancamento": entry.number})
    return s


def reverse_settlement(db: Session, company_id: int, user: User, settlement_id: int, reason: str) -> None:
    s = db.get(Settlement, settlement_id)
    if s is None or s.company_id != company_id:
        raise DomainError("Baixa não encontrada.", status_code=404)
    if s.status != SettlementStatus.ATIVA:
        raise DomainError("Baixa já estornada.", status_code=409)
    reverse_entry(db, company_id, s.journal_entry_id, user, f"Estorno de baixa: {reason}")  # on_entry_reversed atualiza o título
    audit(db, user, "titulo.estornar_baixa", "title", s.title_id, company_id=company_id, after={"baixa": s.id, "motivo": reason})


def _after_settlement_reversal(db: Session, s: Settlement) -> None:
    s.status = SettlementStatus.ESTORNADA
    title = db.get(Title, s.title_id)
    title.paid_principal -= s.principal
    title.status = TitleStatus.ABERTO if title.paid_principal == 0 else TitleStatus.PARCIAL
    db.flush()


def on_entry_reversed(db: Session, entry_id: int) -> None:
    """Mantém títulos coerentes quando o lançamento de uma baixa é estornado diretamente em Lançamentos."""
    s = db.scalar(select(Settlement).where(Settlement.journal_entry_id == entry_id, Settlement.status == SettlementStatus.ATIVA))
    if s:
        _after_settlement_reversal(db, s)
    t = db.scalar(select(Title).where(Title.accrual_entry_id == entry_id))
    if t and t.status != TitleStatus.CANCELADO:
        active = db.scalar(select(func.count()).select_from(Settlement).where(
            Settlement.title_id == t.id, Settlement.status == SettlementStatus.ATIVA))
        if active:
            raise DomainError("Estorne antes as baixas deste título.", status_code=409)
        t.status = TitleStatus.CANCELADO
        t.cancel_reason = "Lançamento de competência estornado"


def cancel_title(db: Session, company_id: int, user: User, title_id: int, reason: str) -> Title:
    if not reason or len(reason.strip()) < 5:
        raise DomainError("Informe o motivo do cancelamento.")
    t = db.get(Title, title_id)
    if t is None or t.company_id != company_id:
        raise DomainError("Título não encontrado.", status_code=404)
    if t.status == TitleStatus.CANCELADO:
        raise DomainError("Título já cancelado.", status_code=409)
    if db.scalar(select(func.count()).select_from(Settlement).where(Settlement.title_id == t.id, Settlement.status == SettlementStatus.ATIVA)):
        raise DomainError("Estorne as baixas antes de cancelar o título.", status_code=409)
    if t.accrual_entry_id:
        reverse_entry(db, company_id, t.accrual_entry_id, user, f"Cancelamento do título: {reason}")
    t.status = TitleStatus.CANCELADO
    t.cancel_reason = reason.strip()
    audit(db, user, "titulo.cancelar", "title", t.id, company_id=company_id, after={"motivo": reason})
    db.flush()
    return t


def title_candidates(db: Session, company_id: int, tx: BankTransaction) -> list[Title]:
    """Títulos em aberto que podem corresponder à movimentação (mesmo sentido e valor do saldo, vencimento próximo)."""
    kind = TitleKind.RECEBER if tx.amount > 0 else TitleKind.PAGAR
    rows = db.scalars(select(Title).where(
        Title.company_id == company_id, Title.kind == kind, Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL]),
        Title.due_date.between(tx.date - timedelta(days=60), tx.date + timedelta(days=60)),
    ).order_by(Title.due_date))
    amt = abs(tx.amount)
    exact = [t for t in rows if t.open_amount == amt]
    return exact


# ------------------------------------------------------------------ transferências

def transfer(db: Session, company_id: int, user: User, from_bank_id: int, to_bank_id: int, d: date, amount: Decimal,
             description: str | None) -> BankTransfer:
    if from_bank_id == to_bank_id:
        raise DomainError("Origem e destino devem ser contas diferentes.")
    a, b = db.get(BankAccount, from_bank_id), db.get(BankAccount, to_bank_id)
    if not a or not b or a.company_id != company_id or b.company_id != company_id:
        raise DomainError("Conta bancária não encontrada.")
    amount = money(amount)
    if amount <= 0:
        raise DomainError("Valor deve ser maior que zero.")
    hist = description or f"Transferência entre contas próprias: {a.bank_name} {a.account_number} → {b.bank_name} {b.account_number}"
    e = create_entry(db, company_id, user, d, hist,
                     [LineInput(account_id=b.ledger_account_id, debit=amount), LineInput(account_id=a.ledger_account_id, credit=amount)],
                     origin=EntryOrigin.FINANCEIRO)
    t = BankTransfer(company_id=company_id, from_account_id=a.ledger_account_id, to_account_id=b.ledger_account_id, date=d,
                     amount=amount, description=hist, journal_entry_id=e.id, created_by=user.id)
    db.add(t)
    db.flush()
    audit(db, user, "transferencia.criar", "bank_transfer", t.id, company_id=company_id, after=snapshot(t))
    return t


# ------------------------------------------------------------------ fluxo de caixa e inadimplência

def cash_account_ids(db: Session, company_id: int) -> list[int]:
    """Contas analíticas de disponibilidades (descendentes da conta superior de 'caixa')."""
    caixa = db.scalar(select(Account).where(Account.company_id == company_id, Account.system_key == "caixa"))
    if caixa is None or caixa.parent_id is None:
        raise DomainError("Conta 'caixa' não encontrada para identificar as disponibilidades.", code="conta_sistema_ausente")
    accounts = list(db.scalars(select(Account).where(Account.company_id == company_id)))
    children: dict[int, list[Account]] = {}
    for a in accounts:
        children.setdefault(a.parent_id, []).append(a)
    out, stack = [], [caixa.parent_id]
    while stack:
        x = stack.pop()
        for c in children.get(x, []):
            if c.is_analytic:
                out.append(c.id)
            else:
                stack.append(c.id)
    return out


def _month_key(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def cash_flow(db: Session, company_id: int, start: date, end: date, today: date | None = None) -> dict:
    today = today or date.today()
    ids = cash_account_ids(db, company_id)
    opening = money(db.scalar(select(func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0))
                              .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
                              .where(JournalLine.account_id.in_(ids), JournalEntry.date < start)))
    # Realizado: movimentos nas contas de disponibilidade, excluindo transferências entre elas.
    rows = db.execute(
        select(JournalEntry.id, JournalEntry.date, JournalLine.account_id, JournalLine.debit, JournalLine.credit)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalLine.company_id == company_id, JournalEntry.date.between(start, end))
        .where(JournalEntry.id.in_(select(JournalLine.entry_id).where(JournalLine.account_id.in_(ids))))
    ).all()
    from app.services.statements import netted_reversals
    skip = netted_reversals(db, company_id, start, end)
    per_entry: dict[int, dict] = {}
    for eid, d, aid, deb, cred in rows:
        if eid in skip:
            continue
        e = per_entry.setdefault(eid, {"date": d, "cash": ZERO})
        if aid in ids:
            e["cash"] += deb - cred
    months: dict[str, dict] = {}
    m = date(start.year, start.month, 1)
    while m <= end:
        months[_month_key(m)] = {"mes": _month_key(m), "entradas": ZERO, "saidas": ZERO, "entradas_previstas": ZERO, "saidas_previstas": ZERO}
        m = add_months(m, 1)
    for e in per_entry.values():
        k = _month_key(e["date"])
        if e["cash"] > 0:
            months[k]["entradas"] += e["cash"]
        elif e["cash"] < 0:
            months[k]["saidas"] += -e["cash"]
    # Previsto: títulos em aberto por vencimento (vencidos entram no mês corrente)
    open_titles = db.scalars(select(Title).where(Title.company_id == company_id,
                                                 Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL]),
                                                 Title.due_date <= end))
    overdue = {"receber": ZERO, "pagar": ZERO}
    for t in open_titles:
        due = t.due_date
        if due < today:
            overdue["receber" if t.kind == TitleKind.RECEBER else "pagar"] += t.open_amount
            due = today
        if due < start:
            continue
        k = _month_key(due)
        if k not in months:
            continue
        months[k]["entradas_previstas" if t.kind == TitleKind.RECEBER else "saidas_previstas"] += t.open_amount
    bal = opening
    out = []
    for k in sorted(months):
        r = months[k]
        bal += r["entradas"] - r["saidas"] + r["entradas_previstas"] - r["saidas_previstas"]
        out.append({**{x: money(v) if isinstance(v, Decimal) else v for x, v in r.items()}, "saldo_final": money(bal)})
    return {"inicio": start, "fim": end, "saldo_inicial": opening, "meses": out,
            "vencidos": {k: money(v) for k, v in overdue.items()}}


def aging(db: Session, company_id: int, kind: TitleKind, at: date) -> dict:
    buckets = [("a_vencer", "A vencer", None, 0), ("1_30", "1 a 30 dias", 1, 30), ("31_60", "31 a 60 dias", 31, 60),
               ("61_90", "61 a 90 dias", 61, 90), ("90_mais", "Mais de 90 dias", 91, None)]
    out = {k: {"faixa": label, "valor": ZERO, "titulos": 0} for k, label, _, _ in buckets}
    by_party: dict[int, Decimal] = {}
    for t in db.scalars(select(Title).where(Title.company_id == company_id, Title.kind == kind,
                                            Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL]))):
        days = (at - t.due_date).days
        for k, _, lo, hi in buckets:
            if (lo is None and days <= 0) or (lo is not None and days >= lo and (hi is None or days <= hi)):
                out[k]["valor"] += t.open_amount
                out[k]["titulos"] += 1
                break
        if days > 0:
            by_party[t.party_id] = by_party.get(t.party_id, ZERO) + t.open_amount
    parties = {p.id: p.name for p in db.scalars(select(Party).where(Party.id.in_(by_party or {0})))}
    total_overdue = sum((v for v in by_party.values()), ZERO)
    total_open = sum((b["valor"] for b in out.values()), ZERO)
    return {
        "data": at, "faixas": [{"chave": k, **{x: money(v) if isinstance(v, Decimal) else v for x, v in out[k].items()}} for k, *_ in buckets],
        "total_aberto": money(total_open), "total_vencido": money(total_overdue),
        "indice_inadimplencia": (total_overdue / total_open * 100).quantize(Decimal("0.01")) if total_open else None,
        "maiores_devedores": sorted([{"party_id": k, "nome": parties.get(k), "vencido": money(v)} for k, v in by_party.items()],
                                    key=lambda x: -x["vencido"])[:10],
    }
