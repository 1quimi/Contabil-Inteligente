import datetime as dt
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, field_validator, Field
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.deps import CompanyCtx, client_ip, require
from app.models import (
    Account,
    AccountingPeriod,
    PeriodStatus,
    AccountType,
    CostCenter,
    CostCenterKind,
    DfcGroup,
    DreGroup,
    EntryOrigin,
    EntryStatus,
    JournalEntry,
    JournalLine,
    Nature,
    StandardHistory,
)
from app.services import ledger, purge_reversals
from app.services.common import DomainError, audit, snapshot

router = APIRouter(prefix="/api/companies/{company_id}", tags=["contabilidade"])


# ------------------------------------------------------------------ plano de contas

class AccountIn(BaseModel):
    parent_id: int | None = None
    code: str = Field(min_length=1, max_length=30, pattern=r"^\d+(\.\d+)*$")
    name: str = Field(min_length=2, max_length=200)
    type: AccountType | None = None
    nature: Nature | None = None
    is_analytic: bool
    dre_group: DreGroup | None = None
    referencial_code: str | None = None
    system_key: str | None = None


class AccountUpdate(BaseModel):
    name: str | None = None
    nature: Nature | None = None
    dre_group: DreGroup | None = None
    dfc_group: DfcGroup | None = None
    referencial_code: str | None = None
    system_key: str | None = None
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if v is None or len(v.strip()) < 2:
            raise ValueError("Informe o nome da conta (mínimo 2 caracteres).")
        return v.strip()[:200]


def acc_out(a: Account) -> dict:
    return {"id": a.id, "parent_id": a.parent_id, "codigo": a.code, "nome": a.name, "tipo": a.type.value, "natureza": a.nature.value,
            "analitica": a.is_analytic, "nivel": a.level, "grupo_dre": a.dre_group.value if a.dre_group else None,
            "grupo_dfc": a.dfc_group.value if a.dfc_group else None,
            "referencial": a.referencial_code, "funcao": a.system_key, "ativa": a.is_active}


@router.get("/accounts")
def list_accounts(ctx: CompanyCtx = Depends(require("contabil.ver"))):
    return [acc_out(a) for a in ctx.db.scalars(select(Account).where(Account.company_id == ctx.company_id).order_by(Account.code))]


@router.post("/accounts", status_code=201)
def create_account(body: AccountIn, request: Request, ctx: CompanyCtx = Depends(require("contabil.plano"))):
    db = ctx.db
    if db.scalar(select(Account.id).where(Account.company_id == ctx.company_id, Account.code == body.code)):
        raise DomainError("Já existe conta com este código.", status_code=409)
    parent = None
    if body.parent_id:
        parent = db.get(Account, body.parent_id)
        if parent is None or parent.company_id != ctx.company_id:
            raise DomainError("Conta superior não encontrada.")
        if parent.is_analytic:
            if db.scalar(select(func.count()).select_from(JournalLine).where(JournalLine.account_id == parent.id)):
                raise DomainError("A conta superior é analítica e já possui lançamentos; não pode receber subcontas.")
            parent.is_analytic = False
        if not body.code.startswith(parent.code + "."):
            raise DomainError(f"O código deve começar com {parent.code}.")
    elif body.type is None:
        raise DomainError("Informe o tipo da conta de primeiro nível.")
    acc_type = parent.type if parent else body.type
    a = Account(
        company_id=ctx.company_id, parent_id=parent.id if parent else None, code=body.code, name=body.name.strip(),
        type=acc_type, nature=body.nature or (parent.nature if parent else
                                             (Nature.DEVEDORA if acc_type in (AccountType.ATIVO, AccountType.DESPESA) else Nature.CREDORA)),
        is_analytic=body.is_analytic, level=body.code.count(".") + 1,
        dre_group=body.dre_group or (parent.dre_group if parent else None),
        referencial_code=body.referencial_code, system_key=body.system_key or None, is_active=True,
    )
    db.add(a)
    db.flush()
    audit(db, ctx.user, "conta.criar", "account", a.id, company_id=ctx.company_id, ip=client_ip(request), after=snapshot(a))
    db.commit()
    return acc_out(a)


@router.patch("/accounts/{account_id}")
def update_account(account_id: int, body: AccountUpdate, request: Request, ctx: CompanyCtx = Depends(require("contabil.plano"))):
    db = ctx.db
    a = db.get(Account, account_id)
    if a is None or a.company_id != ctx.company_id:
        raise HTTPException(404, "Conta não encontrada.")
    before = snapshot(a)
    data = body.model_dump(exclude_unset=True)
    if "system_key" in data:
        data["system_key"] = data["system_key"] or None
        if data["system_key"] and db.scalar(select(Account.id).where(
                Account.company_id == ctx.company_id, Account.system_key == data["system_key"], Account.id != a.id)):
            raise DomainError("Esta função já está vinculada a outra conta.", status_code=409)
    for k, v in data.items():
        setattr(a, k, v)
    audit(db, ctx.user, "conta.alterar", "account", a.id, company_id=ctx.company_id, ip=client_ip(request), before=before, after=snapshot(a))
    db.commit()
    return acc_out(a)


# ------------------------------------------------------------------ centros de custo e históricos

class CostCenterIn(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=2, max_length=200)
    kind: CostCenterKind = CostCenterKind.CENTRO_CUSTO
    is_active: bool = True


@router.get("/cost-centers")
def list_cc(ctx: CompanyCtx = Depends(require("contabil.ver"))):
    return [{"id": c.id, "codigo": c.code, "nome": c.name, "tipo": c.kind.value, "ativo": c.is_active}
            for c in ctx.db.scalars(select(CostCenter).where(CostCenter.company_id == ctx.company_id).order_by(CostCenter.code))]


@router.post("/cost-centers", status_code=201)
def create_cc(body: CostCenterIn, request: Request, ctx: CompanyCtx = Depends(require("contabil.plano"))):
    if ctx.db.scalar(select(CostCenter.id).where(CostCenter.company_id == ctx.company_id, CostCenter.code == body.code)):
        raise DomainError("Já existe centro com este código.", status_code=409)
    c = CostCenter(company_id=ctx.company_id, code=body.code, name=body.name, kind=body.kind, is_active=body.is_active)
    ctx.db.add(c)
    ctx.db.flush()
    audit(ctx.db, ctx.user, "centro_custo.criar", "cost_center", c.id, company_id=ctx.company_id, ip=client_ip(request), after=snapshot(c))
    ctx.db.commit()
    return {"id": c.id}


@router.put("/cost-centers/{cc_id}")
def update_cc(cc_id: int, body: CostCenterIn, request: Request, ctx: CompanyCtx = Depends(require("contabil.plano"))):
    c = ctx.db.get(CostCenter, cc_id)
    if c is None or c.company_id != ctx.company_id:
        raise HTTPException(404, "Centro de custo não encontrado.")
    before = snapshot(c)
    c.code, c.name, c.kind, c.is_active = body.code, body.name, body.kind, body.is_active
    audit(ctx.db, ctx.user, "centro_custo.alterar", "cost_center", c.id, company_id=ctx.company_id, ip=client_ip(request),
          before=before, after=snapshot(c))
    ctx.db.commit()
    return {"id": c.id}


class HistoryIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    text: str = Field(min_length=2, max_length=300)


@router.get("/histories")
def list_histories(ctx: CompanyCtx = Depends(require("contabil.ver"))):
    return [{"id": h.id, "codigo": h.code, "texto": h.text}
            for h in ctx.db.scalars(select(StandardHistory).where(StandardHistory.company_id == ctx.company_id).order_by(StandardHistory.code))]


@router.post("/histories", status_code=201)
def create_history(body: HistoryIn, request: Request, ctx: CompanyCtx = Depends(require("contabil.plano"))):
    if ctx.db.scalar(select(StandardHistory.id).where(StandardHistory.company_id == ctx.company_id, StandardHistory.code == body.code)):
        raise DomainError("Já existe histórico com este código.", status_code=409)
    h = StandardHistory(company_id=ctx.company_id, code=body.code, text=body.text)
    ctx.db.add(h)
    ctx.db.flush()
    audit(ctx.db, ctx.user, "historico.criar", "standard_history", h.id, company_id=ctx.company_id, ip=client_ip(request), after=snapshot(h))
    ctx.db.commit()
    return {"id": h.id}


# ------------------------------------------------------------------ lançamentos

class ApportionmentIn(BaseModel):
    cost_center_id: int
    percent: Decimal


class LineIn(BaseModel):
    account_id: int
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")
    cost_center_id: int | None = None
    history: str | None = None
    rateio: list[ApportionmentIn] = []


class EntryIn(BaseModel):
    date: dt.date
    history: str = Field(min_length=3)
    document: str | None = None
    lines: list[LineIn]


class ReverseIn(BaseModel):
    reason: str = Field(min_length=5)
    date: dt.date | None = None


def entry_out(e: JournalEntry) -> dict:
    return {
        "id": e.id, "numero": e.number, "data": e.date, "historico": e.history, "documento": e.document, "origem": e.origin.value,
        "status": e.status.value, "total": e.total, "estorno_de": e.reversal_of_id, "estornado_por": e.reversed_by_id,
        "motivo_estorno": e.reversal_reason, "criado_em": e.created_at,
        "partidas": [{"id": l.id, "account_id": l.account_id, "codigo": l.account.code, "conta": l.account.name, "debito": l.debit,
                      "credito": l.credit, "centro_custo_id": l.cost_center_id, "historico": l.history} for l in e.lines],
    }


def _entries_filter(company_id: int, start: date | None, end: date | None, origin: EntryOrigin | None, status: str | None,
                    q: str | None, account_id: int | None):
    stmt = select(JournalEntry).where(JournalEntry.company_id == company_id)
    if start:
        stmt = stmt.where(JournalEntry.date >= start)
    if end:
        stmt = stmt.where(JournalEntry.date <= end)
    if origin:
        stmt = stmt.where(JournalEntry.origin == origin)
    if status == "ATIVOS":  # sem os estornados e sem os próprios estornos
        stmt = stmt.where(JournalEntry.status == EntryStatus.CONTABILIZADO, JournalEntry.origin != EntryOrigin.ESTORNO)
    elif status:
        try:
            stmt = stmt.where(JournalEntry.status == EntryStatus(status))
        except ValueError:
            raise DomainError("Status inválido.")
    if q:
        stmt = stmt.where(JournalEntry.history.ilike(f"%{q}%"))
    if account_id:
        stmt = stmt.where(JournalEntry.id.in_(select(JournalLine.entry_id).where(JournalLine.account_id == account_id)))
    return stmt


@router.get("/entries")
def list_entries(start: date | None = None, end: date | None = None, origin: EntryOrigin | None = None, status: str | None = None,
                 q: str | None = None, account_id: int | None = None, limit: int = 100, offset: int = 0,
                 ctx: CompanyCtx = Depends(require("contabil.ver"))):
    stmt = _entries_filter(ctx.company_id, start, end, origin, status, q, account_id) \
        .options(selectinload(JournalEntry.lines).selectinload(JournalLine.account))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.scalars(stmt.order_by(JournalEntry.date.desc(), JournalEntry.number.desc()).limit(min(limit, 500)).offset(offset))
    return {"total": total, "itens": [entry_out(e) for e in rows]}


@router.get("/entries/{entry_id}")
def get_entry(entry_id: int, ctx: CompanyCtx = Depends(require("contabil.ver"))):
    e = ctx.db.get(JournalEntry, entry_id)
    if e is None or e.company_id != ctx.company_id:
        raise HTTPException(404, "Lançamento não encontrado.")
    return entry_out(e)


@router.post("/entries", status_code=201)
def create_entry(body: EntryIn, ctx: CompanyCtx = Depends(require("contabil.lancar"))):
    e = ledger.create_entry(
        ctx.db, ctx.company_id, ctx.user, body.date, body.history,
        [ledger.LineInput(account_id=l.account_id, debit=l.debit, credit=l.credit, cost_center_id=l.cost_center_id, history=l.history,
                          apportionment=[ledger.Apportionment(r.cost_center_id, r.percent) for r in l.rateio]) for l in body.lines],
        origin=EntryOrigin.RATEIO if any(l.rateio for l in body.lines) else EntryOrigin.MANUAL, document=body.document,
    )
    ctx.db.commit()
    ctx.db.refresh(e)
    return entry_out(e)


@router.post("/entries/{entry_id}/reverse", status_code=201)
def reverse(entry_id: int, body: ReverseIn, ctx: CompanyCtx = Depends(require("contabil.estornar"))):
    rev = ledger.reverse_entry(ctx.db, ctx.company_id, entry_id, ctx.user, body.reason, body.date)
    ctx.db.commit()
    ctx.db.refresh(rev)
    return entry_out(rev)


class ReverseBatchIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=2000)
    reason: str = Field(min_length=5, max_length=500)


@router.post("/entries/reverse-batch")
def reverse_batch(body: ReverseBatchIn, ctx: CompanyCtx = Depends(require("contabil.estornar"))):
    """Exclui (estorna) vários lançamentos de uma vez. Cada um é estornado com o motivo; os que não podem ser
    estornados (estornos, já estornados, baixa ativa etc.) ficam como estão e o motivo volta na resposta."""
    done, errors = 0, []
    for eid in dict.fromkeys(body.ids):
        sp = ctx.db.begin_nested()
        try:
            ledger.reverse_entry(ctx.db, ctx.company_id, eid, ctx.user, body.reason)
            sp.commit()
            done += 1
        except DomainError as ex:
            sp.rollback()
            e = ctx.db.get(JournalEntry, eid)
            errors.append(f"Lançamento nº {e.number if e and e.company_id == ctx.company_id else eid}: {ex.message}")
    ctx.db.commit()
    return {"estornados": done, "nao_estornados": len(errors), "mensagens": errors[:50]}


class ReverseAllIn(BaseModel):
    start: date | None = None
    end: date | None = None
    origin: EntryOrigin | None = None
    q: str | None = None
    reason: str = Field(min_length=5, max_length=500)
    confirmacao: str


def _reversible(ctx: CompanyCtx, start, end, origin, q):
    stmt = _entries_filter(ctx.company_id, start, end, origin, "ATIVOS", q, None) \
        .where(JournalEntry.origin != EntryOrigin.ENCERRAMENTO)
    return list(ctx.db.scalars(stmt.order_by(JournalEntry.date.desc(), JournalEntry.number.desc())))


@router.get("/entries/reverse-all/preview")
def reverse_all_preview(start: date | None = None, end: date | None = None, origin: EntryOrigin | None = None,
                        q: str | None = None, ctx: CompanyCtx = Depends(require("contabil.estornar"))):
    rows = _reversible(ctx, start, end, origin, q)
    closed = {(p.year, p.month) for p in ctx.db.scalars(select(AccountingPeriod).where(
        AccountingPeriod.company_id == ctx.company_id, AccountingPeriod.status != PeriodStatus.ABERTO))}
    return {"lancamentos": len(rows), "em_periodo_encerrado": sum(1 for e in rows if (e.date.year, e.date.month) in closed),
            "confirmacao": "EXCLUIR"}


@router.post("/entries/reverse-all")
def reverse_all(body: ReverseAllIn, ctx: CompanyCtx = Depends(require("contabil.estornar"))):
    """Exclui (estorna) todos os lançamentos ativos do filtro, menos os de encerramento. Baixas são estornadas antes dos
    títulos; o que não puder ser estornado fica como está e o motivo volta na resposta."""
    if body.confirmacao.strip().upper() != "EXCLUIR":
        raise DomainError("Para confirmar, digite EXCLUIR.")
    pending = [e.id for e in _reversible(ctx, body.start, body.end, body.origin, body.q)]
    if not pending:
        raise DomainError("Não há lançamentos para excluir com esses filtros.", status_code=409)
    done, errors = 0, {}
    for _ in range(3):  # uma baixa ativa impede estornar o título; nas passadas seguintes ela já foi estornada
        retry = []
        for eid in pending:
            e = ctx.db.get(JournalEntry, eid)
            if e is None or e.status != EntryStatus.CONTABILIZADO:
                continue
            sp = ctx.db.begin_nested()
            try:
                ledger.reverse_entry(ctx.db, ctx.company_id, eid, ctx.user, body.reason)
                sp.commit()
                done += 1
                errors.pop(eid, None)
            except DomainError as ex:
                sp.rollback()
                errors[eid] = f"Lançamento nº {e.number}: {ex.message}"
                retry.append(eid)
        if not retry or len(retry) == len(pending):
            break
        pending = retry
    audit(ctx.db, ctx.user, "lancamentos.excluir_todos", "company", ctx.company_id, company_id=ctx.company_id,
          after={"estornados": done, "nao_estornados": len(errors), "inicio": str(body.start or ""), "fim": str(body.end or ""),
                 "origem": body.origin.value if body.origin else "todas", "motivo": body.reason})
    ctx.db.commit()
    return {"estornados": done, "nao_estornados": len(errors), "mensagens": list(errors.values())[:50]}


class PurgeReversalsIn(BaseModel):
    start: date | None = None
    end: date | None = None
    reason: str = Field(min_length=5, max_length=500)
    confirmacao: str


@router.get("/entries/purge-reversals/preview")
def purge_reversals_preview(start: date | None = None, end: date | None = None,
                            ctx: CompanyCtx = Depends(require("contabil.reabrir"))):
    return purge_reversals.preview(ctx.db, ctx.company_id, start, end)


@router.post("/entries/purge-reversals")
def purge_reversals_(body: PurgeReversalsIn, ctx: CompanyCtx = Depends(require("contabil.reabrir"))):
    """Apaga de vez os pares lançamento + estorno do filtro (somam zero; os saldos não mudam). Fica registrado na auditoria."""
    out = purge_reversals.purge(ctx.db, ctx.company_id, ctx.user, body.start, body.end, body.reason, body.confirmacao)
    ctx.db.commit()
    return out


# ------------------------------------------------------------------ períodos

class ReopenIn(BaseModel):
    reason: str = Field(min_length=10)


def period_out(p: AccountingPeriod) -> dict:
    return {"id": p.id, "ano": p.year, "mes": p.month, "status": p.status.value, "encerrado_em": p.closed_at}


@router.get("/periods")
def list_periods(year: int | None = None, ctx: CompanyCtx = Depends(require("contabil.ver"))):
    y = year or date.today().year
    existing = {p.month: p for p in ctx.db.scalars(select(AccountingPeriod).where(
        AccountingPeriod.company_id == ctx.company_id, AccountingPeriod.year == y))}
    counts = dict(ctx.db.execute(
        select(func.extract("month", JournalEntry.date), func.count()).where(
            JournalEntry.company_id == ctx.company_id, func.extract("year", JournalEntry.date) == y)
        .group_by(func.extract("month", JournalEntry.date))).all())
    apurado = ctx.db.scalar(select(func.count()).select_from(JournalEntry).where(
        JournalEntry.company_id == ctx.company_id, JournalEntry.origin == EntryOrigin.ENCERRAMENTO,
        JournalEntry.status == EntryStatus.CONTABILIZADO, JournalEntry.date == date(y, 12, 31)))
    out = []
    for m in range(1, 13):
        p = existing.get(m)
        out.append({"ano": y, "mes": m, "status": p.status.value if p else "ABERTO", "encerrado_em": p.closed_at if p else None,
                    "lancamentos": int(counts.get(m, 0) or counts.get(Decimal(m), 0) or 0)})
    return {"ano": y, "resultado_apurado": bool(apurado), "periodos": out}


@router.post("/periods/{year}/{month}/close")
def close_period(year: int, month: int, ctx: CompanyCtx = Depends(require("contabil.encerrar"))):
    if not 1 <= month <= 12:
        raise DomainError("Mês inválido.")
    p = ledger.close_period(ctx.db, ctx.company_id, year, month, ctx.user)
    ctx.db.commit()
    return period_out(p)


@router.post("/periods/{year}/{month}/reopen")
def reopen_period(year: int, month: int, body: ReopenIn, ctx: CompanyCtx = Depends(require("contabil.reabrir"))):
    p = ledger.reopen_period(ctx.db, ctx.company_id, year, month, ctx.user, body.reason)
    ctx.db.commit()
    return period_out(p)


@router.post("/fiscal-years/{year}/close")
def close_year(year: int, ctx: CompanyCtx = Depends(require("contabil.encerrar"))):
    entries = ledger.close_fiscal_year(ctx.db, ctx.company_id, year, ctx.user)
    ctx.db.commit()
    return {"lancamentos": [{"id": e.id, "numero": e.number, "historico": e.history, "total": e.total} for e in entries]}
