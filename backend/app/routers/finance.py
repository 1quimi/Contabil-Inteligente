import datetime as dt
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.deps import CompanyCtx, require
from app.models import (
    Account,
    BankAccount,
    BankTransaction,
    BankTransfer,
    CostCenter,
    JournalEntry,
    Party,
    PartyKind,
    Settlement,
    SettlementStatus,
    Title,
    TitleKind,
    TitleStatus,
)
from app.services import auto_settle, finance
from app.services.common import DomainError, audit, money, only_digits, snapshot, valid_cnpj, valid_cpf

router = APIRouter(prefix="/api/companies/{company_id}", tags=["financeiro"])
ZERO = Decimal("0.00")


# ------------------------------------------------------------------ clientes e fornecedores

class PartyIn(BaseModel):
    kind: PartyKind
    name: str = Field(min_length=2, max_length=200)
    document: str | None = None
    email: str | None = Field(None, max_length=254)
    phone: str | None = Field(None, max_length=30)
    default_account_id: int | None = None
    notes: str | None = None
    is_active: bool = True


def party_out(p: Party) -> dict:
    return {"id": p.id, "tipo": p.kind.value, "nome": p.name, "documento": p.document, "email": p.email, "telefone": p.phone,
            "conta_padrao_id": p.default_account_id, "observacoes": p.notes, "ativo": p.is_active}


def _clean_party(db, company_id: int, body: PartyIn) -> dict:
    doc = only_digits(body.document) or None
    if doc and not ((len(doc) == 11 and valid_cpf(doc)) or (len(doc) == 14 and valid_cnpj(doc))):
        raise DomainError("CPF ou CNPJ inválido.")
    if body.default_account_id:
        a = db.get(Account, body.default_account_id)
        if a is None or a.company_id != company_id or not a.is_analytic:
            raise DomainError("Conta padrão deve ser uma conta analítica da empresa.")
    return {"kind": body.kind, "name": body.name.strip(), "document": doc, "email": (body.email or "").strip() or None,
            "phone": (body.phone or "").strip() or None, "default_account_id": body.default_account_id,
            "notes": body.notes, "is_active": body.is_active}


@router.get("/parties")
def list_parties(kind: PartyKind | None = None, q: str | None = None, ativos: bool = False,
                 ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    stmt = select(Party).where(Party.company_id == ctx.company_id)
    if kind == PartyKind.CLIENTE:
        stmt = stmt.where(Party.kind.in_([PartyKind.CLIENTE, PartyKind.AMBOS]))
    elif kind == PartyKind.FORNECEDOR:
        stmt = stmt.where(Party.kind.in_([PartyKind.FORNECEDOR, PartyKind.AMBOS]))
    if q:
        stmt = stmt.where(or_(Party.name.ilike(f"%{q}%"), Party.document.like(f"%{only_digits(q) or q}%")))
    if ativos:
        stmt = stmt.where(Party.is_active.is_(True))
    return [party_out(p) for p in ctx.db.scalars(stmt.order_by(Party.name))]


@router.post("/parties", status_code=201)
def create_party(body: PartyIn, ctx: CompanyCtx = Depends(require("financeiro.lancar"))):
    data = _clean_party(ctx.db, ctx.company_id, body)
    if data["document"] and ctx.db.scalar(select(Party).where(Party.company_id == ctx.company_id, Party.document == data["document"])):
        raise DomainError("Já existe cadastro com este CPF/CNPJ.", status_code=409)
    p = Party(company_id=ctx.company_id, **data)
    ctx.db.add(p)
    ctx.db.flush()
    audit(ctx.db, ctx.user, "pessoa.criar", "party", p.id, company_id=ctx.company_id, after=snapshot(p))
    ctx.db.commit()
    return party_out(p)


@router.put("/parties/{party_id}")
def update_party(party_id: int, body: PartyIn, ctx: CompanyCtx = Depends(require("financeiro.lancar"))):
    p = ctx.db.get(Party, party_id)
    if p is None or p.company_id != ctx.company_id:
        raise DomainError("Cadastro não encontrado.", status_code=404)
    data = _clean_party(ctx.db, ctx.company_id, body)
    if data["document"] and ctx.db.scalar(select(Party).where(Party.company_id == ctx.company_id, Party.document == data["document"],
                                                              Party.id != p.id)):
        raise DomainError("Já existe cadastro com este CPF/CNPJ.", status_code=409)
    before = snapshot(p)
    for k, v in data.items():
        setattr(p, k, v)
    ctx.db.flush()
    audit(ctx.db, ctx.user, "pessoa.editar", "party", p.id, company_id=ctx.company_id, before=before, after=snapshot(p))
    ctx.db.commit()
    return party_out(p)


# ------------------------------------------------------------------ títulos

class TitleIn(BaseModel):
    kind: TitleKind
    party_id: int
    description: str = Field(min_length=3, max_length=300)
    amount: Decimal = Field(gt=0)
    issue_date: dt.date
    competence_date: dt.date | None = None
    due_date: dt.date
    account_id: int
    cost_center_id: int | None = None
    document_number: str | None = Field(None, max_length=60)
    installments: int = Field(1, ge=1, le=120)
    recurrence: int = Field(1, ge=1, le=60)
    late_fee_pct: Decimal = Field(Decimal("0"), ge=0, le=100)
    monthly_interest_pct: Decimal = Field(Decimal("0"), ge=0, le=100)
    accrue: bool = True


def title_out(db, t: Title, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    party = db.get(Party, t.party_id)
    acc = db.get(Account, t.account_id)
    cc = db.get(CostCenter, t.cost_center_id) if t.cost_center_id else None
    entry = db.get(JournalEntry, t.accrual_entry_id) if t.accrual_entry_id else None
    open_ = t.status in (TitleStatus.ABERTO, TitleStatus.PARCIAL)
    return {
        "id": t.id, "tipo": t.kind.value, "status": t.status.value,
        "situacao": "VENCIDO" if open_ and t.due_date < today else t.status.value,
        "pessoa": {"id": party.id, "nome": party.name, "documento": party.document},
        "descricao": t.description, "documento": t.document_number,
        "emissao": t.issue_date, "competencia": t.competence_date, "vencimento": t.due_date,
        "valor": t.amount, "pago": t.paid_principal, "em_aberto": money(t.open_amount),
        "conta": {"id": acc.id, "codigo": acc.code, "nome": acc.name},
        "centro_custo": {"id": cc.id, "codigo": cc.code, "nome": cc.name} if cc else None,
        "parcela": t.installment, "parcelas": t.installments, "grupo": t.group_key,
        "multa_pct": t.late_fee_pct, "juros_mes_pct": t.monthly_interest_pct,
        "lancamento_competencia": entry.number if entry else None, "motivo_cancelamento": t.cancel_reason,
    }


def settlement_out(db, s: Settlement) -> dict:
    e = db.get(JournalEntry, s.journal_entry_id)
    ba = db.get(BankAccount, s.bank_account_id) if s.bank_account_id else None
    return {"id": s.id, "data": s.date, "principal": s.principal, "juros": s.interest, "multa": s.fine, "desconto": s.discount,
            "total": s.total, "status": s.status.value, "lancamento": e.number, "lancamento_id": e.id,
            "conta": f"{ba.bank_name} {ba.agency}/{ba.account_number}" if ba else "Caixa",
            "movimentacao_bancaria_id": s.bank_transaction_id}


@router.get("/titles")
def list_titles(kind: TitleKind, status: str | None = None, party_id: int | None = None,
                due_from: dt.date | None = None, due_to: dt.date | None = None, q: str | None = None,
                ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    today = dt.date.today()
    stmt = select(Title).where(Title.company_id == ctx.company_id, Title.kind == kind)
    if status == "EM_ABERTO":
        stmt = stmt.where(Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL]))
    elif status == "VENCIDO":
        stmt = stmt.where(Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL]), Title.due_date < today)
    elif status:
        try:
            stmt = stmt.where(Title.status == TitleStatus(status))
        except ValueError:
            raise DomainError("Situação inválida.")
    if party_id:
        stmt = stmt.where(Title.party_id == party_id)
    if due_from:
        stmt = stmt.where(Title.due_date >= due_from)
    if due_to:
        stmt = stmt.where(Title.due_date <= due_to)
    if q:
        stmt = stmt.where(or_(Title.description.ilike(f"%{q}%"), Title.document_number.ilike(f"%{q}%")))
    items = [title_out(ctx.db, t, today) for t in ctx.db.scalars(stmt.order_by(Title.due_date, Title.id).limit(1000))]
    last: dict[int, Settlement] = {}
    if items:
        for st in ctx.db.scalars(select(Settlement).where(Settlement.title_id.in_([i["id"] for i in items]),
                                                          Settlement.status == SettlementStatus.ATIVA).order_by(Settlement.date, Settlement.id)):
            last[st.title_id] = st
    for i in items:
        st = last.get(i["id"])
        i["ultima_baixa"] = {"data": st.date, "pelo_extrato": st.bank_transaction_id is not None} if st else None
    counts = dict(ctx.db.execute(select(Title.status, func.count()).where(
        Title.company_id == ctx.company_id, Title.kind == kind).group_by(Title.status)).all())
    overdue = ctx.db.scalar(select(func.count()).select_from(Title).where(
        Title.company_id == ctx.company_id, Title.kind == kind, Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL]),
        Title.due_date < today))
    # Totais de tudo o que está em aberto (não dependem da aba escolhida)
    open_items = [title_out(ctx.db, t, today) for t in ctx.db.scalars(select(Title).where(
        Title.company_id == ctx.company_id, Title.kind == kind, Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL])))]
    return {
        "contagem": {"EM_ABERTO": counts.get(TitleStatus.ABERTO, 0) + counts.get(TitleStatus.PARCIAL, 0), "VENCIDO": overdue or 0,
                     "QUITADO": counts.get(TitleStatus.QUITADO, 0), "CANCELADO": counts.get(TitleStatus.CANCELADO, 0),
                     "TODOS": sum(counts.values())},
        "itens": items,
        "totais": {
            "em_aberto": money(sum((i["em_aberto"] for i in open_items), ZERO)),
            "vencido": money(sum((i["em_aberto"] for i in open_items if i["situacao"] == "VENCIDO"), ZERO)),
            "vence_7_dias": money(sum((i["em_aberto"] for i in open_items
                                      if today <= i["vencimento"] <= today + dt.timedelta(days=7)), ZERO)),
        },
    }


@router.post("/titles", status_code=201)
def create_titles(body: TitleIn, ctx: CompanyCtx = Depends(require("financeiro.lancar"))):
    party = ctx.db.get(Party, body.party_id)
    if party is None or party.company_id != ctx.company_id or not party.is_active:
        raise DomainError("Cliente/fornecedor não encontrado ou inativo.")
    if body.installments > 1 and body.recurrence > 1:
        raise DomainError("Use parcelamento ou recorrência, não ambos.")
    titles = finance.create_titles(ctx.db, ctx.company_id, ctx.user, finance.TitleInput(
        kind=body.kind, party_id=body.party_id, description=body.description.strip(), amount=body.amount,
        issue_date=body.issue_date, competence_date=body.competence_date or body.issue_date, due_date=body.due_date,
        account_id=body.account_id, cost_center_id=body.cost_center_id, document_number=body.document_number,
        installments=body.installments, recurrence=body.recurrence, late_fee_pct=body.late_fee_pct,
        monthly_interest_pct=body.monthly_interest_pct, accrue=body.accrue))
    auto_settle.run(ctx.db, ctx.company_id, ctx.user)  # movimentação do extrato já importada com o mesmo valor: baixa
    ctx.db.commit()
    return [title_out(ctx.db, t) for t in titles]


class AutoSettleIn(BaseModel):
    bank_account_id: int | None = None
    incluir_classificadas: bool = False


@router.post("/titles/auto-settle")
def auto_settle_titles(body: AutoSettleIn, ctx: CompanyCtx = Depends(require("financeiro.lancar"))):
    """Baixa os títulos em aberto que têm movimentação no extrato com o mesmo valor (e concilia)."""
    res = auto_settle.run(ctx.db, ctx.company_id, ctx.user, body.bank_account_id, body.incluir_classificadas)
    ctx.db.commit()
    return res


def _title(ctx: CompanyCtx, title_id: int) -> Title:
    t = ctx.db.get(Title, title_id)
    if t is None or t.company_id != ctx.company_id:
        raise DomainError("Título não encontrado.", status_code=404)
    return t


@router.get("/titles/{title_id}")
def get_title(title_id: int, ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    t = _title(ctx, title_id)
    sets = ctx.db.scalars(select(Settlement).where(Settlement.title_id == t.id).order_by(Settlement.date, Settlement.id))
    return {**title_out(ctx.db, t), "baixas": [settlement_out(ctx.db, s) for s in sets]}


@router.get("/titles/{title_id}/charges")
def title_charges(title_id: int, date: dt.date, ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    return finance.suggested_charges(_title(ctx, title_id), date)


class SettleIn(BaseModel):
    date: dt.date | None = None
    principal: Decimal = Field(gt=0)
    interest: Decimal = Decimal("0")
    fine: Decimal = Decimal("0")
    discount: Decimal = Decimal("0")
    bank_account_id: int | None = None
    bank_transaction_id: int | None = None


@router.post("/titles/{title_id}/settlements", status_code=201)
def settle(title_id: int, body: SettleIn, ctx: CompanyCtx = Depends(require("financeiro.lancar"))):
    if not body.date and not body.bank_transaction_id:
        raise DomainError("Informe a data da baixa.")
    s = finance.settle(ctx.db, ctx.company_id, ctx.user, title_id, body.date, body.principal, body.interest, body.fine,
                       body.discount, body.bank_account_id, body.bank_transaction_id)
    ctx.db.commit()
    return settlement_out(ctx.db, s)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


@router.post("/settlements/{settlement_id}/reverse")
def reverse_settlement(settlement_id: int, body: ReasonIn, ctx: CompanyCtx = Depends(require("financeiro.estornar"))):
    finance.reverse_settlement(ctx.db, ctx.company_id, ctx.user, settlement_id, body.reason)
    ctx.db.commit()
    return {"ok": True}


@router.post("/titles/{title_id}/cancel")
def cancel_title(title_id: int, body: ReasonIn, ctx: CompanyCtx = Depends(require("financeiro.estornar"))):
    t = finance.cancel_title(ctx.db, ctx.company_id, ctx.user, title_id, body.reason)
    ctx.db.commit()
    return title_out(ctx.db, t)


@router.get("/bank-transactions/{tx_id}/title-candidates")
def title_candidates(tx_id: int, ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    tx = ctx.db.get(BankTransaction, tx_id)
    if tx is None or tx.company_id != ctx.company_id:
        raise DomainError("Movimentação não encontrada.", status_code=404)
    return [title_out(ctx.db, t) for t in finance.title_candidates(ctx.db, ctx.company_id, tx)]


# ------------------------------------------------------------------ transferências

class TransferIn(BaseModel):
    from_bank_account_id: int
    to_bank_account_id: int
    date: dt.date
    amount: Decimal = Field(gt=0)
    description: str | None = Field(None, max_length=300)


def transfer_out(db, t: BankTransfer) -> dict:
    a, b = db.get(Account, t.from_account_id), db.get(Account, t.to_account_id)
    e = db.get(JournalEntry, t.journal_entry_id)
    return {"id": t.id, "data": t.date, "valor": t.amount, "historico": t.description, "origem": a.name, "destino": b.name,
            "lancamento": e.number, "estornado": e.status.value == "ESTORNADO"}


@router.get("/transfers")
def list_transfers(ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    rows = ctx.db.scalars(select(BankTransfer).where(BankTransfer.company_id == ctx.company_id)
                          .order_by(BankTransfer.date.desc(), BankTransfer.id.desc()).limit(200))
    return [transfer_out(ctx.db, t) for t in rows]


@router.post("/transfers", status_code=201)
def create_transfer(body: TransferIn, ctx: CompanyCtx = Depends(require("financeiro.lancar"))):
    t = finance.transfer(ctx.db, ctx.company_id, ctx.user, body.from_bank_account_id, body.to_bank_account_id, body.date,
                         body.amount, (body.description or "").strip() or None)
    ctx.db.commit()
    return transfer_out(ctx.db, t)


# ------------------------------------------------------------------ fluxo de caixa e inadimplência

@router.get("/cash-flow")
def cash_flow(start: dt.date, end: dt.date, ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    if start > end:
        raise DomainError("Data inicial maior que a final.")
    if (end - start).days > 3 * 366:
        raise DomainError("Período máximo de 3 anos.")
    return finance.cash_flow(ctx.db, ctx.company_id, start, end)


@router.get("/aging")
def aging(kind: TitleKind = TitleKind.RECEBER, at: dt.date | None = None, ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    return finance.aging(ctx.db, ctx.company_id, kind, at or dt.date.today())


@router.get("/finance-summary")
def finance_summary(ctx: CompanyCtx = Depends(require("financeiro.ver"))):
    """Resumo para o painel: em aberto, vencido e a vencer em 7 dias, por tipo."""
    today = dt.date.today()
    out = {}
    for kind in TitleKind:
        base = (Title.company_id == ctx.company_id, Title.kind == kind, Title.status.in_([TitleStatus.ABERTO, TitleStatus.PARCIAL]))
        open_amt = Title.amount - Title.paid_principal

        def total(*extra):
            return money(ctx.db.scalar(select(func.coalesce(func.sum(open_amt), 0)).where(*base, *extra)))

        out[kind.value.lower()] = {
            "em_aberto": total(), "vencido": total(Title.due_date < today),
            "vence_7_dias": total(Title.due_date.between(today, today + dt.timedelta(days=7))),
            "titulos_vencidos": ctx.db.scalar(select(func.count()).select_from(Title).where(*base, Title.due_date < today)),
        }
    return out
