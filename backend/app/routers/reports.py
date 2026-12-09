from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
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
    FinancialNotes,
    JournalEntry,
    JournalLine,
    OfxImport,
    TxStatus,
    User,
)
from app.services import export, reports, statements
from app.services.common import DomainError, audit, money
from app.services.ledger import not_closing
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


@router.get(P + "/journal/pending-bank")
def journal_pending_bank(start: date, end: date, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return reports.journal_pending_bank(ctx.db, ctx.company_id, start, end)


@router.get(P + "/ledger/{account_id}")
def ledger_(account_id: int, start: date, end: date, ocultar_estornados: bool = False,
            ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return reports.general_ledger(ctx.db, ctx.company_id, account_id, start, end, ocultar_estornados)


def _monthly_result(db, company_id: int, months: list[tuple[int, int]]) -> list[dict]:
    first = date(months[0][0], months[0][1], 1)
    _, last = reports.month_range(*months[-1])
    ym = func.to_char(JournalEntry.date, "YYYY-MM")
    rows = db.execute(
        select(ym, Account.type, func.sum(JournalLine.credit - JournalLine.debit))
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .join(Account, Account.id == JournalLine.account_id)
        .where(JournalLine.company_id == company_id, JournalEntry.date.between(first, last),
               not_closing(), Account.type.in_([AccountType.RECEITA, AccountType.DESPESA]))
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


# ------------------------------------------------------------------ DFC, DMPL, DLPA e notas explicativas

@router.get(P + "/cash-flow-statement")
def cash_flow_statement(start: date, end: date, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return statements.cash_flow_statement(ctx.db, ctx.company_id, start, end)


@router.get(P + "/equity-statement")
def equity_statement(start: date, end: date, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return statements.equity_statement(ctx.db, ctx.company_id, start, end)


@router.get(P + "/retained-earnings")
def retained_earnings(start: date, end: date, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return statements.retained_earnings_statement(ctx.db, ctx.company_id, start, end)


# Estrutura usual das notas explicativas (NBC TG 1000 / ITG 1000). Os textos ficam vazios:
# o conteúdo é redigido pelo contador responsável, nunca gerado automaticamente.
DEFAULT_NOTE_TITLES = [
    "Contexto operacional",
    "Base de preparação e apresentação das demonstrações contábeis",
    "Principais práticas contábeis",
    "Caixa e equivalentes de caixa",
    "Contas a receber de clientes",
    "Estoques",
    "Imobilizado e intangível",
    "Fornecedores",
    "Obrigações trabalhistas e tributárias",
    "Empréstimos e financiamentos",
    "Patrimônio líquido",
    "Receita operacional",
    "Contingências",
    "Eventos subsequentes",
]


class NoteSection(BaseModel):
    titulo: str = Field(min_length=2, max_length=200)
    texto: str = Field("", max_length=20000)


class NotesIn(BaseModel):
    secoes: list[NoteSection] = Field(max_length=60)


def _notes(db, company_id: int, year: int) -> dict:
    n = db.scalar(select(FinancialNotes).where(FinancialNotes.company_id == company_id, FinancialNotes.year == year))
    if n is None:
        return {"ano": year, "salvo": False, "atualizado_em": None, "secoes": [{"titulo": t, "texto": ""} for t in DEFAULT_NOTE_TITLES]}
    return {"ano": year, "salvo": True, "atualizado_em": n.updated_at, "secoes": n.sections}


@router.get(P + "/notes/{year}")
def get_notes(year: int, ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return _notes(ctx.db, ctx.company_id, year)


@router.put(P + "/notes/{year}")
def put_notes(year: int, body: NotesIn, ctx: CompanyCtx = Depends(require("relatorios.notas"))):
    if not 1900 <= year <= 2200:
        raise DomainError("Exercício inválido.")
    secs = [{"titulo": s.titulo.strip(), "texto": s.texto} for s in body.secoes]
    n = ctx.db.scalar(select(FinancialNotes).where(FinancialNotes.company_id == ctx.company_id, FinancialNotes.year == year))
    before = {"secoes": n.sections} if n else None
    if n is None:
        n = FinancialNotes(company_id=ctx.company_id, year=year, sections=secs, updated_by=ctx.user.id)
        ctx.db.add(n)
    else:
        n.sections = secs
        n.updated_by = ctx.user.id
    ctx.db.flush()
    audit(ctx.db, ctx.user, "notas.salvar", "financial_notes", n.id, company_id=ctx.company_id, before=before, after={"secoes": secs})
    ctx.db.commit()
    return _notes(ctx.db, ctx.company_id, year)


# ------------------------------------------------------------------ exportação PDF / Excel / CSV

# Demonstrações e livros que levam as assinaturas do representante legal e do contador (CRC).
SIGNED = {"balance-sheet", "income-statement", "cash-flow-statement", "equity-statement", "retained-earnings", "notes",
          "journal", "trial-balance"}


@router.get(P + "/signatures")
def report_signatures(ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    return export.signatures(ctx.company)


def _req(v, name):
    if v is None:
        raise DomainError(f"Parâmetro obrigatório: {name}.")
    return v


@router.get(P + "/export/{name}")
def export_report(name: str, format: str = "pdf", start: date | None = None, end: date | None = None, at: date | None = None,
                  compare_at: date | None = None, compare_start: date | None = None, compare_end: date | None = None,
                  account_id: int | None = None, year: int | None = None, todas: bool = False,
                  ctx: CompanyCtx = Depends(require("relatorios.ver"))):
    db, cid = ctx.db, ctx.company_id
    company = f"{ctx.company.razao_social} - CNPJ {ctx.company.cnpj}"
    if name == "trial-balance":
        t = export.trial_balance_table(reports.trial_balance(db, cid, _req(start, "start"), _req(end, "end"), not todas), company)
    elif name == "balance-sheet":
        t = export.balance_sheet_table(reports.balance_sheet(db, cid, _req(at, "at"), compare_at, start), company)
    elif name == "income-statement":
        t = export.income_statement_table(reports.income_statement(db, cid, _req(start, "start"), _req(end, "end"),
                                                                   compare_start, compare_end), company)
    elif name == "journal":
        t = export.journal_table(reports.journal_book(db, cid, _req(start, "start"), _req(end, "end")), company, start, end)
    elif name == "ledger":
        t = export.ledger_table(reports.general_ledger(db, cid, _req(account_id, "account_id"), _req(start, "start"), _req(end, "end")), company)
    elif name == "cash-flow-statement":
        t = export.dfc_table(statements.cash_flow_statement(db, cid, _req(start, "start"), _req(end, "end")), company)
    elif name == "equity-statement":
        t = export.dmpl_table(statements.equity_statement(db, cid, _req(start, "start"), _req(end, "end")), company)
    elif name == "retained-earnings":
        t = export.dlpa_table(statements.retained_earnings_statement(db, cid, _req(start, "start"), _req(end, "end")), company)
    elif name == "notes":
        t = export.notes_table(_notes(db, cid, _req(year, "year")), company)
        if not t.rows:
            raise DomainError("Nenhuma nota explicativa redigida para este exercício.")
    else:
        raise DomainError("Relatório não encontrado.", status_code=404)
    if name in SIGNED:
        t.signatures = export.signature_pairs(ctx.company)
    data, mime, ext = export.render(t, format)
    audit(db, ctx.user, "relatorio.exportar", "report", None, company_id=cid, after={"relatorio": name, "formato": format})
    db.commit()
    fname = f"{name}-{cid}-{date.today().isoformat()}.{ext}"
    return Response(content=data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{fname}"'})
