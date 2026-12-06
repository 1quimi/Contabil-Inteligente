from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.deps import CompanyCtx, company_role, current_user, require
from app.db import get_db
from app.models import (
    Account,
    AccountType,
    BankAccount,
    BankTransaction,
    Company,
    EntryOrigin,
    JournalEntry,
    JournalLine,
    OfxImport,
    TxStatus,
    User,
)
from app.services import reports
from app.services.common import money
from app.services.permissions import has_permission

router = APIRouter(tags=["relatórios"])
P = "/api/companies/{company_id}/reports"


@router.get(P + "/trial-balance")
def trial_balance(start: date, end: date, todas: bool = False, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return reports.trial_balance(ctx.db, ctx.company_id, start, end, only_with_movement=not todas)


@router.get(P + "/balance-sheet")
def balance_sheet(at: date, compare_at: date | None = None, start: date | None = None, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return reports.balance_sheet(ctx.db, ctx.company_id, at, compare_at, start)


@router.get(P + "/income-statement")
def income_statement(start: date, end: date, compare_start: date | None = None, compare_end: date | None = None,
                     ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return reports.income_statement(ctx.db, ctx.company_id, start, end, compare_start, compare_end)


@router.get(P + "/journal")
def journal(start: date, end: date, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return reports.journal_book(ctx.db, ctx.company_id, start, end)


@router.get(P + "/ledger/{account_id}")
def ledger_(account_id: int, start: date, end: date, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return reports.general_ledger(ctx.db, ctx.company_id, account_id, start, end)


def _monthly_result(db, company_id: int, months: list[tuple[int, int]]) -> list[dict]:
    first = date(months[0][0], months[0][1], 1)
    _, last = reports.month_range(*months[-1])
    ym = func.to_char(JournalEntry.date, "YYYY-MM")
    rows = db.execute(
        select(ym, Account.type, func.sum(JournalLine.credit - JournalLine.debit))
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .join(Account, Account.id == JournalLine.account_id)
        .where(JournalLine.company_id == company_id, JournalEntry.date.between(first, last),
               JournalEntry.origin != EntryOrigin.ENCERRAMENTO, Account.type.in_([AccountType.RECEITA, AccountType.DESPESA]))
        .group_by(ym, Account.type)
    ).all()
    data = {}
    for k, t, v in rows:
        data.setdefault(k, {})[t] = money(v)
    out = []
    for y, m in months:
        k = f"{y}-{m:02d}"
        rec = data.get(k, {}).get(AccountType.RECEITA, Decimal("0"))
        desp = -data.get(k, {}).get(AccountType.DESPESA, Decimal("0"))
        out.append({"mes": k, "receitas": money(rec), "despesas": money(desp), "resultado": money(rec - desp)})
    return out


@router.get("/api/companies/{company_id}/dashboard")
def dashboard(year: int | None = None, month: int | None = None, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    db, cid = ctx.db, ctx.company_id
    today = date.today()
    y, m = year or today.year, month or today.month
    months = []
    yy, mm = y, m
    for _ in range(12):
        months.insert(0, (yy, mm))
        mm -= 1
        if mm == 0:
            yy, mm = yy - 1, 12
    series = _monthly_result(db, cid, months)
    start, end = reports.month_range(y, m)
    ytd = reports.income_statement(db, cid, date(y, 1, 1), end)["resultado_liquido"]
    banks = []
    for b in db.scalars(select(BankAccount).where(BankAccount.company_id == cid, BankAccount.is_active.is_(True))):
        from app.services.ledger import account_balance
        last = db.scalar(select(OfxImport).where(OfxImport.bank_account_id == b.id, OfxImport.ledger_balance.is_not(None))
                         .order_by(OfxImport.ledger_balance_date.desc(), OfxImport.id.desc()).limit(1))
        banks.append({"id": b.id, "nome": f"{b.bank_name} {b.agency}/{b.account_number}",
                      "saldo_contabil": account_balance(db, cid, b.ledger_account_id, end),
                      "saldo_extrato": last.ledger_balance if last else None, "data_extrato": last.ledger_balance_date if last else None})
    # Evolução patrimonial: ativo e PL ao fim de cada mês
    patrimonio = []
    for yy, mm in months[-6:]:
        _, e = reports.month_range(yy, mm)
        bs = reports.balance_sheet(db, cid, e)
        patrimonio.append({"mes": f"{yy}-{mm:02d}", "ativo": bs["totais"]["ativo"], "patrimonio_liquido": bs["totais"]["patrimonio_liquido"]})
    pend = dict(db.execute(select(BankTransaction.status, func.count()).where(BankTransaction.company_id == cid)
                           .group_by(BankTransaction.status)).all())
    cur = series[-1]
    return {
        "competencia": f"{y}-{m:02d}",
        "lancamentos_total": db.scalar(select(func.count()).select_from(JournalEntry).where(JournalEntry.company_id == cid)),
        "lancamentos_mes": db.scalar(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.company_id == cid, JournalEntry.date.between(start, end))),
        "receitas_mes": cur["receitas"], "despesas_mes": cur["despesas"], "resultado_mes": cur["resultado"],
        "resultado_acumulado_ano": ytd,
        "saldo_bancario_consolidado": money(sum((b["saldo_contabil"] for b in banks), Decimal("0"))),
        "contas_bancarias": banks,
        "movimentacoes_pendentes": pend.get(TxStatus.PENDENTE, 0),
        "serie_mensal": series, "evolucao_patrimonial": patrimonio,
    }


@router.get("/api/overview")
def overview(user: User = Depends(current_user), db=Depends(get_db)):
    """Visão do escritório: empresas acessíveis e pendências contábeis de cada uma."""
    out = []
    for c in db.scalars(select(Company).where(Company.office_id == user.office_id, Company.is_active.is_(True)).order_by(Company.razao_social)):
        role = company_role(db, user, c)
        if not role or not has_permission(role, "relatorios.ver"):
            continue
        pend = db.scalar(select(func.count()).select_from(BankTransaction).where(
            BankTransaction.company_id == c.id, BankTransaction.status == TxStatus.PENDENTE)) or 0
        entries = db.scalar(select(func.count()).select_from(JournalEntry).where(JournalEntry.company_id == c.id)) or 0
        last_import = db.scalar(select(func.max(OfxImport.end_date)).where(OfxImport.company_id == c.id))
        out.append({"id": c.id, "razao_social": c.razao_social, "cnpj": c.cnpj, "lancamentos": entries,
                    "movimentacoes_pendentes": pend, "extrato_ate": last_import,
                    "pendencias": (["Movimentações bancárias sem classificação"] if pend else [])
                    + (["Extrato bancário desatualizado (mais de 35 dias)"]
                       if last_import and last_import < date.today() - timedelta(days=35) else [])})
    return {"empresas": len(out), "lancamentos": sum(e["lancamentos"] for e in out),
            "empresas_com_pendencias": sum(1 for e in out if e["pendencias"]), "itens": out}
