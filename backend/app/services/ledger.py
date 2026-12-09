"""Escrituração contábil: partidas dobradas, períodos, estorno e encerramento."""
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import and_, case, exists, func, select
from sqlalchemy.orm import Session, aliased

from app.models import (
    Account,
    AccountingPeriod,
    AccountType,
    BankTransaction,
    Company,
    CostCenter,
    EntryOrigin,
    EntryStatus,
    JournalEntry,
    JournalLine,
    PeriodStatus,
    Reconciliation,
    TxStatus,
    User,
)
from app.services.common import DomainError, audit, money, snapshot


@dataclass
class Apportionment:
    cost_center_id: int
    percent: Decimal


@dataclass
class LineInput:
    account_id: int
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")
    cost_center_id: int | None = None
    history: str | None = None
    apportionment: list[Apportionment] = field(default_factory=list)


def split_apportionment(amount: Decimal, parts: list[Apportionment]) -> list[tuple[int, Decimal]]:
    """Rateio: divide o valor entre centros de custo; a diferença de arredondamento vai para a última parte."""
    total_pct = sum((money(p.percent) for p in parts), Decimal("0"))
    if total_pct != Decimal("100.00"):
        raise DomainError(f"O rateio deve somar 100% (soma atual: {total_pct}%).")
    out, acc = [], Decimal("0")
    for i, p in enumerate(parts):
        if i == len(parts) - 1:
            v = amount - acc
        else:
            v = money(amount * Decimal(p.percent) / Decimal(100))
            acc += v
        if v > 0:
            out.append((p.cost_center_id, v))
    return out


# ---------------------------------------------------------------- períodos

def get_period(db: Session, company_id: int, year: int, month: int, create: bool = True) -> AccountingPeriod | None:
    p = db.scalar(
        select(AccountingPeriod).where(
            AccountingPeriod.company_id == company_id, AccountingPeriod.year == year, AccountingPeriod.month == month
        )
    )
    if p is None and create:
        p = AccountingPeriod(company_id=company_id, year=year, month=month, status=PeriodStatus.ABERTO)
        db.add(p)
        db.flush()
    return p


def ensure_open(db: Session, company_id: int, d: date) -> None:
    p = get_period(db, company_id, d.year, d.month, create=False)
    if p and p.status == PeriodStatus.ENCERRADO:
        raise DomainError(
            f"O período {d.month:02d}/{d.year} está encerrado. Reabra o período (com justificativa) "
            "ou lance em uma competência aberta.",
            status_code=409,
            code="periodo_encerrado",
        )


def _first_entry_date(db: Session, company_id: int) -> date | None:
    return db.scalar(select(func.min(JournalEntry.date)).where(JournalEntry.company_id == company_id))


def close_period(db: Session, company_id: int, year: int, month: int, user: User) -> AccountingPeriod:
    first = _first_entry_date(db, company_id)
    if first:
        y, m = first.year, first.month
        while (y, m) < (year, month):
            prev = get_period(db, company_id, y, m, create=False)
            if prev is None or prev.status != PeriodStatus.ENCERRADO:
                raise DomainError(
                    f"Encerre antes o período {m:02d}/{y}. Os períodos devem ser encerrados em ordem.",
                    status_code=409,
                    code="ordem_encerramento",
                )
            m += 1
            if m == 13:
                y, m = y + 1, 1
    p = get_period(db, company_id, year, month)
    if p.status == PeriodStatus.ENCERRADO:
        raise DomainError("Período já encerrado.", status_code=409)
    before = snapshot(p)
    p.status = PeriodStatus.ENCERRADO
    p.closed_at = datetime.now(timezone.utc)
    p.closed_by = user.id
    audit(db, user, "periodo.encerrar", "accounting_period", p.id, company_id=company_id, before=before, after=snapshot(p))
    return p


def reopen_period(db: Session, company_id: int, year: int, month: int, user: User, reason: str) -> AccountingPeriod:
    if not reason or len(reason.strip()) < 10:
        raise DomainError("Informe uma justificativa (mínimo de 10 caracteres) para reabrir o período.")
    later = db.scalar(
        select(AccountingPeriod).where(
            AccountingPeriod.company_id == company_id,
            AccountingPeriod.status == PeriodStatus.ENCERRADO,
            (AccountingPeriod.year * 100 + AccountingPeriod.month) > year * 100 + month,
        )
    )
    if later:
        raise DomainError(
            f"Reabra antes o período {later.month:02d}/{later.year}. Os períodos devem ser reabertos do mais recente para o mais antigo.",
            status_code=409,
        )
    p = get_period(db, company_id, year, month, create=False)
    if not p or p.status != PeriodStatus.ENCERRADO:
        raise DomainError("O período não está encerrado.", status_code=409)
    before = snapshot(p)
    p.status = PeriodStatus.ABERTO
    p.closed_at = None
    p.closed_by = None
    audit(
        db, user, "periodo.reabrir", "accounting_period", p.id, company_id=company_id,
        before=before, after={**snapshot(p), "justificativa": reason.strip()},
    )
    return p


# ---------------------------------------------------------------- lançamentos

def _next_number(db: Session, company_id: int) -> int:
    # Bloqueia a linha da empresa para serializar a numeração sequencial.
    db.execute(select(Company.id).where(Company.id == company_id).with_for_update())
    n = db.scalar(select(func.max(JournalEntry.number)).where(JournalEntry.company_id == company_id))
    purged = db.scalar(select(Company.last_purged_entry_number).where(Company.id == company_id))
    return max(n or 0, purged or 0) + 1


def create_entry(
    db: Session,
    company_id: int,
    user: User | None,
    entry_date: date,
    history: str,
    lines: list[LineInput],
    origin: EntryOrigin = EntryOrigin.MANUAL,
    document: str | None = None,
    reversal_of_id: int | None = None,
    reversal_reason: str | None = None,
) -> JournalEntry:
    if not history or not history.strip():
        raise DomainError("O histórico do lançamento é obrigatório.")
    # Expande rateios
    expanded: list[tuple[int, Decimal, Decimal, int | None, str | None]] = []
    for ln in lines:
        d, c = money(ln.debit), money(ln.credit)
        if d < 0 or c < 0:
            raise DomainError("Valores de débito e crédito não podem ser negativos.")
        if (d > 0) == (c > 0):
            raise DomainError("Cada partida deve ter valor somente a débito ou somente a crédito.")
        if ln.apportionment:
            for cc, v in split_apportionment(d or c, ln.apportionment):
                expanded.append((ln.account_id, v if d else Decimal("0"), v if c else Decimal("0"), cc, ln.history))
        else:
            expanded.append((ln.account_id, d, c, ln.cost_center_id, ln.history))
    if len(expanded) < 2:
        raise DomainError("Um lançamento precisa de pelo menos uma partida a débito e uma a crédito.")
    total_d = sum((e[1] for e in expanded), Decimal("0"))
    total_c = sum((e[2] for e in expanded), Decimal("0"))
    if total_d != total_c:
        raise DomainError(
            f"Partidas dobradas: total de débitos (R$ {total_d}) diferente do total de créditos (R$ {total_c}).",
            code="desbalanceado",
        )
    if total_d <= 0:
        raise DomainError("O valor do lançamento deve ser maior que zero.")

    acc_ids = {e[0] for e in expanded}
    accounts = {a.id: a for a in db.scalars(select(Account).where(Account.id.in_(acc_ids)))}
    for aid in acc_ids:
        a = accounts.get(aid)
        if a is None or a.company_id != company_id:
            raise DomainError(f"Conta {aid} não pertence a esta empresa.")
        if not a.is_analytic:
            raise DomainError(f"A conta {a.code} - {a.name} é sintética e não recebe lançamentos.")
        if not a.is_active:
            raise DomainError(f"A conta {a.code} - {a.name} está inativa.")
    cc_ids = {e[3] for e in expanded if e[3]}
    if cc_ids:
        valid = set(db.scalars(select(CostCenter.id).where(CostCenter.id.in_(cc_ids), CostCenter.company_id == company_id)))
        if valid != cc_ids:
            raise DomainError("Centro de custo inválido para esta empresa.")

    ensure_open(db, company_id, entry_date)
    get_period(db, company_id, entry_date.year, entry_date.month)

    entry = JournalEntry(
        company_id=company_id,
        number=_next_number(db, company_id),
        date=entry_date,
        history=history.strip(),
        document=document,
        origin=origin,
        status=EntryStatus.CONTABILIZADO,
        reversal_of_id=reversal_of_id,
        reversal_reason=reversal_reason,
        total=total_d,
        created_by=user.id if user else None,
    )
    db.add(entry)
    db.flush()
    for aid, d, c, cc, h in expanded:
        db.add(JournalLine(entry_id=entry.id, company_id=company_id, account_id=aid, debit=d, credit=c, cost_center_id=cc, history=h))
    db.flush()
    audit(
        db, user, "lancamento.criar", "journal_entry", entry.id, company_id=company_id,
        after={
            "numero": entry.number, "data": entry_date, "historico": entry.history, "origem": origin, "total": total_d,
            "partidas": [{"conta": accounts[a].code, "debito": d, "credito": c, "centro_custo": cc} for a, d, c, cc, _ in expanded],
        },
    )
    return entry


def reverse_entry(
    db: Session, company_id: int, entry_id: int, user: User, reason: str, reversal_date: date | None = None
) -> JournalEntry:
    if not reason or len(reason.strip()) < 5:
        raise DomainError("Informe o motivo do estorno.")
    entry = db.scalar(
        select(JournalEntry).where(JournalEntry.id == entry_id, JournalEntry.company_id == company_id).with_for_update()
    )
    if entry is None:
        raise DomainError("Lançamento não encontrado.", status_code=404)
    if entry.status == EntryStatus.ESTORNADO:
        raise DomainError("Este lançamento já foi estornado.", status_code=409)
    if entry.origin == EntryOrigin.ESTORNO:
        raise DomainError("Um lançamento de estorno não pode ser estornado. Faça um novo lançamento.", status_code=409)
    if reversal_date is None:
        p = get_period(db, company_id, entry.date.year, entry.date.month, create=False)
        reversal_date = entry.date if not p or p.status == PeriodStatus.ABERTO else date.today()
    if reversal_date < entry.date:
        raise DomainError("A data do estorno não pode ser anterior à data do lançamento original.")
    rev = create_entry(
        db, company_id, user, reversal_date,
        f"Estorno do lançamento nº {entry.number}: {reason.strip()}",
        [LineInput(account_id=l.account_id, debit=l.credit, credit=l.debit, cost_center_id=l.cost_center_id, history=l.history)
         for l in entry.lines],
        origin=EntryOrigin.ESTORNO,
        reversal_of_id=entry.id,
        reversal_reason=reason.strip(),
    )
    entry.status = EntryStatus.ESTORNADO
    entry.reversed_by_id = rev.id
    # Movimentações bancárias vinculadas voltam a ficar pendentes.
    line_ids = [l.id for l in entry.lines]
    recs = db.scalars(select(Reconciliation).where(Reconciliation.journal_line_id.in_(line_ids))).all()
    tx_ids = {r.bank_transaction_id for r in recs}
    for r in recs:
        db.delete(r)
    for tx in db.scalars(select(BankTransaction).where(
        (BankTransaction.journal_entry_id == entry.id) | (BankTransaction.id.in_(tx_ids or {0}))
    )):
        tx.status = TxStatus.PENDENTE
        tx.journal_entry_id = None
    from app.services.finance import on_entry_reversed
    from app.services.payroll import on_entry_reversed as payroll_reversed
    from app.services.nfse_contabil import on_entry_reversed as nfse_reversed
    on_entry_reversed(db, entry.id)
    payroll_reversed(db, entry.id)
    nfse_reversed(db, entry.id)
    audit(db, user, "lancamento.estornar", "journal_entry", entry.id, company_id=company_id,
          after={"estorno_id": rev.id, "estorno_numero": rev.number, "motivo": reason.strip()})
    db.flush()
    return rev


# ---------------------------------------------------------------- saldos

def not_closing():
    """Condição SQL: fora os lançamentos de encerramento do exercício e os estornos deles. Um encerramento estornado
    soma zero com o seu estorno; tirar só um dos dois dobraria (ou zeraria) o resultado do ano."""
    orig = aliased(JournalEntry)
    return and_(JournalEntry.origin != EntryOrigin.ENCERRAMENTO,
                ~exists().where(orig.id == JournalEntry.reversal_of_id, orig.origin == EntryOrigin.ENCERRAMENTO))


def closing_entry_ids(db: Session, company_id: int) -> set[int]:
    """Ids dos lançamentos de encerramento e dos estornos deles."""
    ids = set(db.scalars(select(JournalEntry.id).where(JournalEntry.company_id == company_id,
                                                       JournalEntry.origin == EntryOrigin.ENCERRAMENTO)))
    if ids:
        ids |= set(db.scalars(select(JournalEntry.id).where(JournalEntry.reversal_of_id.in_(ids))))
    return ids


@dataclass
class Movement:
    previous: Decimal = Decimal("0")  # saldo anterior (débito - crédito)
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")

    @property
    def current(self) -> Decimal:
        return self.previous + self.debit - self.credit


def movements(
    db: Session, company_id: int, start: date | None, end: date, exclude_closing: bool = False
) -> dict[int, Movement]:
    """Saldo anterior a `start`, débitos e créditos entre `start` e `end` por conta analítica."""
    q = (
        select(
            JournalLine.account_id,
            func.sum(case((JournalEntry.date < start, JournalLine.debit - JournalLine.credit), else_=0)) if start else func.sum(0),
            func.sum(case((JournalEntry.date >= start, JournalLine.debit), else_=0)) if start else func.sum(JournalLine.debit),
            func.sum(case((JournalEntry.date >= start, JournalLine.credit), else_=0)) if start else func.sum(JournalLine.credit),
        )
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalLine.company_id == company_id, JournalEntry.date <= end)
        .group_by(JournalLine.account_id)
    )
    if exclude_closing:
        q = q.where(not_closing())
    out = {}
    for aid, prev, d, c in db.execute(q):
        out[aid] = Movement(money(prev), money(d), money(c))
    return out


def account_balance(db: Session, company_id: int, account_id: int, until: date) -> Decimal:
    v = db.scalar(
        select(func.coalesce(func.sum(JournalLine.debit - JournalLine.credit), 0))
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalLine.company_id == company_id, JournalLine.account_id == account_id, JournalEntry.date <= until)
    )
    return money(v)


# ---------------------------------------------------------------- encerramento anual

def _account_by_key(db: Session, company_id: int, key: str) -> Account:
    a = db.scalar(select(Account).where(Account.company_id == company_id, Account.system_key == key))
    if a is None or not a.is_analytic:
        raise DomainError(
            f"Conta com a função '{key}' não encontrada no plano de contas. Vincule a função a uma conta analítica.",
            code="conta_sistema_ausente",
        )
    return a


def close_fiscal_year(db: Session, company_id: int, year: int, user: User) -> list[JournalEntry]:
    """Apuração do resultado: zera receitas e despesas contra a conta de apuração e transfere
    o resultado para Lucros ou Prejuízos Acumulados, em 31/12."""
    end = date(year, 12, 31)
    exists = db.scalar(
        select(JournalEntry.id).where(
            JournalEntry.company_id == company_id,
            JournalEntry.origin == EntryOrigin.ENCERRAMENTO,
            JournalEntry.status == EntryStatus.CONTABILIZADO,
            JournalEntry.date == end,
        )
    )
    if exists:
        raise DomainError(f"O resultado de {year} já foi apurado. Estorne a apuração para refazê-la.", status_code=409)
    ensure_open(db, company_id, end)
    are = _account_by_key(db, company_id, "apuracao_resultado")
    result_accounts = {
        a.id: a for a in db.scalars(
            select(Account).where(Account.company_id == company_id, Account.type.in_([AccountType.RECEITA, AccountType.DESPESA]))
        )
    }
    mv = movements(db, company_id, None, end)
    lines: list[LineInput] = []
    net = Decimal("0")  # débito - crédito acumulado das contas de resultado
    for aid, m in sorted(mv.items()):
        if aid not in result_accounts or m.current == 0:
            continue
        bal = m.current
        net += bal
        if bal > 0:
            lines.append(LineInput(account_id=aid, credit=bal))
        else:
            lines.append(LineInput(account_id=aid, debit=-bal))
    if not lines:
        raise DomainError(f"Não há saldos em contas de resultado para apurar em {year}.")
    if net > 0:
        lines.append(LineInput(account_id=are.id, debit=net))
    elif net < 0:
        lines.append(LineInput(account_id=are.id, credit=-net))
    created = [create_entry(db, company_id, user, end, f"Apuração do resultado do exercício {year}", lines, origin=EntryOrigin.ENCERRAMENTO)]
    profit = -net
    if profit > 0:
        dest = _account_by_key(db, company_id, "lucros_acumulados")
        created.append(create_entry(db, company_id, user, end, f"Transferência do lucro do exercício {year}",
                                    [LineInput(account_id=are.id, debit=profit), LineInput(account_id=dest.id, credit=profit)],
                                    origin=EntryOrigin.ENCERRAMENTO))
    elif profit < 0:
        dest = _account_by_key(db, company_id, "prejuizos_acumulados")
        created.append(create_entry(db, company_id, user, end, f"Transferência do prejuízo do exercício {year}",
                                    [LineInput(account_id=dest.id, debit=-profit), LineInput(account_id=are.id, credit=-profit)],
                                    origin=EntryOrigin.ENCERRAMENTO))
    audit(db, user, "exercicio.apurar", "company", company_id, company_id=company_id,
          after={"exercicio": year, "resultado": profit, "lancamentos": [e.number for e in created]})
    return created
