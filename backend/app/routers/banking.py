from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.config import get_settings
from app.deps import CompanyCtx, client_ip, require
from app.models import (
    Account,
    BankAccount,
    BankTransaction,
    ClassificationRule,
    Confidence,
    Direction,
    MatchType,
    OfxImport,
    TxNature,
    TxStatus,
)
from app.services import banking, reconciliation
from app.services.classifier import nature_from_account
from app.services.common import DomainError, audit, snapshot
from app.services.permissions import has_permission

router = APIRouter(prefix="/api/companies/{company_id}", tags=["bancos"])


# ------------------------------------------------------------------ contas bancárias

class BankAccountIn(BaseModel):
    bank_code: str
    agency: str = Field(min_length=1)
    account_number: str = Field(min_length=1)
    description: str | None = None
    ledger_account_id: int | None = None


def ba_out(db, b: BankAccount) -> dict:
    acc = db.get(Account, b.ledger_account_id)
    return {"id": b.id, "banco": b.bank_code, "nome_banco": b.bank_name, "agencia": b.agency, "conta": b.account_number,
            "descricao": b.description, "ativa": b.is_active,
            "conta_contabil": {"id": acc.id, "codigo": acc.code, "nome": acc.name}}


@router.get("/bank-accounts")
def list_bank_accounts(ctx: CompanyCtx = Depends(require("banco.ver"))):
    return [ba_out(ctx.db, b) for b in ctx.db.scalars(select(BankAccount).where(BankAccount.company_id == ctx.company_id).order_by(BankAccount.id))]


@router.post("/bank-accounts", status_code=201)
def create_bank_account(body: BankAccountIn, ctx: CompanyCtx = Depends(require("contabil.plano"))):
    b = banking.create_bank_account(ctx.db, ctx.company_id, ctx.user, body.bank_code, body.agency, body.account_number,
                                    body.description, body.ledger_account_id)
    ctx.db.commit()
    return ba_out(ctx.db, b)


# ------------------------------------------------------------------ importação OFX

def import_out(i: OfxImport) -> dict:
    return {"id": i.id, "arquivo": i.filename, "bank_account_id": i.bank_account_id, "instituicao": i.org, "banco_arquivo": i.file_bank_id,
            "conta_arquivo": i.file_account_id, "inicio": i.start_date, "fim": i.end_date, "saldo": i.ledger_balance,
            "data_saldo": i.ledger_balance_date, "total": i.total_transactions, "importadas": i.imported_transactions,
            "duplicadas": i.duplicate_transactions, "importado_em": i.imported_at}


@router.post("/ofx-imports", status_code=201)
async def upload_ofx(file: UploadFile = File(...), bank_account_id: int | None = Form(None),
                     ctx: CompanyCtx = Depends(require("banco.importar"))):
    raw = await file.read(get_settings().ofx_max_bytes + 1)
    if len(raw) > get_settings().ofx_max_bytes:
        raise DomainError("Arquivo maior que o limite de 5 MB.")
    res = banking.import_ofx(ctx.db, ctx.company_id, ctx.user, file.filename or "extrato.ofx", raw, bank_account_id)
    ctx.db.commit()
    return {"instituicao": res["bank_name"],
            "extratos": [{**import_out(r["import"]), "contabilizadas_automaticamente": r["auto_posted"],
                          "titulos_baixados": r["settled"]} for r in res["results"]]}


@router.get("/ofx-imports")
def list_imports(ctx: CompanyCtx = Depends(require("banco.ver"))):
    return [import_out(i) for i in ctx.db.scalars(select(OfxImport).where(OfxImport.company_id == ctx.company_id).order_by(OfxImport.id.desc()))]


# ------------------------------------------------------------------ movimentações

def tx_out(t: BankTransaction, accounts: dict, db=None) -> dict:
    sa = accounts.get(t.suggested_account_id)
    posted = banking.posting_info(db, t) if db is not None and t.status in (TxStatus.CONTABILIZADO, TxStatus.CONCILIADO) else None
    return {
        "id": t.id, "bank_account_id": t.bank_account_id, "import_id": t.import_id, "fitid": t.fitid, "data": t.date, "valor": t.amount,
        "tipo": t.trntype, "descricao": t.description, "documento": t.checknum, "status": t.status.value,
        "possivel_duplicado_de": t.possible_duplicate_of_id,
        "sugestao": {"account_id": t.suggested_account_id, "codigo": sa.code if sa else None, "conta": sa.name if sa else None,
                     "centro_custo_id": t.suggested_cost_center_id,
                     "natureza": t.suggested_nature.value if t.suggested_nature else None,
                     "confianca": t.confidence, "nivel": t.confidence_level.value if t.confidence_level else None,
                     "motivo": t.classification_reason, "regra_id": t.rule_id},
        "lancamento_id": t.journal_entry_id, "motivo_ignorado": t.ignore_reason, "contabilizacao": posted,
    }


@router.get("/bank-transactions")
def list_transactions(bank_account_id: int | None = None, status: TxStatus | None = None, level: Confidence | None = None,
                      start: date | None = None, end: date | None = None, q: str | None = None, import_id: int | None = None,
                      limit: int = 200, offset: int = 0, ctx: CompanyCtx = Depends(require("banco.ver"))):
    stmt = select(BankTransaction).where(BankTransaction.company_id == ctx.company_id)
    if bank_account_id:
        stmt = stmt.where(BankTransaction.bank_account_id == bank_account_id)
    if status:
        stmt = stmt.where(BankTransaction.status == status)
    if level:
        stmt = stmt.where(BankTransaction.confidence_level == level)
    if start:
        stmt = stmt.where(BankTransaction.date >= start)
    if end:
        stmt = stmt.where(BankTransaction.date <= end)
    if import_id:
        stmt = stmt.where(BankTransaction.import_id == import_id)
    if q:
        stmt = stmt.where(BankTransaction.description.ilike(f"%{q}%"))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = list(ctx.db.scalars(stmt.order_by(BankTransaction.date.desc(), BankTransaction.id.desc()).limit(min(limit, 1000)).offset(offset)))
    accs = {a.id: a for a in ctx.db.scalars(select(Account).where(Account.id.in_({r.suggested_account_id for r in rows if r.suggested_account_id} or {0})))}
    return {"total": total, "itens": [tx_out(t, accs, ctx.db) for t in rows]}


def _tx(ctx: CompanyCtx, tx_id: int) -> BankTransaction:
    t = ctx.db.get(BankTransaction, tx_id)
    if t is None or t.company_id != ctx.company_id:
        raise HTTPException(404, "Movimentação não encontrada.")
    return t


class ApproveIn(BaseModel):
    account_id: int
    cost_center_id: int | None = None
    history: str | None = None
    nature: TxNature | None = None
    # Ensinar o sistema: cria regra para as próximas movimentações semelhantes
    criar_regra: bool = False
    regra_automatica: bool = False
    padrao: str | None = None


@router.post("/bank-transactions/{tx_id}/approve", status_code=201)
def approve(tx_id: int, body: ApproveIn, ctx: CompanyCtx = Depends(require("banco.classificar"))):
    t = _tx(ctx, tx_id)
    if body.nature in (TxNature.RECEITA, TxNature.DESPESA):
        acc = ctx.db.get(Account, body.account_id)
        if acc and nature_from_account(acc) != body.nature:
            raise DomainError("A natureza informada não corresponde ao tipo da conta escolhida.")
    entry = banking.post_transaction(ctx.db, ctx.company_id, ctx.user, t, body.account_id, body.cost_center_id, body.history,
                                     nature=body.nature)
    rule_id = None
    reclassified = 0
    if body.criar_regra:
        if body.regra_automatica and not has_permission(ctx.role, "banco.regras"):
            raise HTTPException(403, "Somente perfis com permissão de regras podem aprovar regras automáticas.")
        r = banking.create_rule_from_tx(ctx.db, ctx.company_id, ctx.user, t, body.account_id, body.cost_center_id,
                                        body.regra_automatica, body.padrao)
        rule_id = r.id
        reclassified = banking.reclassify_pending(ctx.db, ctx.company_id)
    ctx.db.commit()
    return {"lancamento_id": entry.id, "lancamento_numero": entry.number, "regra_id": rule_id, "reclassificadas": reclassified}


class EditIn(BaseModel):
    account_id: int
    cost_center_id: int | None = None
    history: str | None = None
    nature: TxNature | None = None
    reason: str | None = Field(None, max_length=500)


@router.post("/bank-transactions/{tx_id}/edit")
def edit(tx_id: int, body: EditIn, ctx: CompanyCtx = Depends(require("banco.classificar"))):
    """Corrige conta, centro de custo ou histórico de uma movimentação já contabilizada (estorno + novo lançamento)."""
    t = _tx(ctx, tx_id)
    if body.nature in (TxNature.RECEITA, TxNature.DESPESA):
        acc = ctx.db.get(Account, body.account_id)
        if acc and nature_from_account(acc) != body.nature:
            raise DomainError("A natureza informada não corresponde ao tipo da conta escolhida.")
    entry = banking.edit_transaction(ctx.db, ctx.company_id, ctx.user, t, body.account_id, body.cost_center_id,
                                     (body.history or "").strip() or None, body.nature, body.reason)
    ctx.db.commit()
    return {"lancamento_id": entry.id, "lancamento_numero": entry.number}


class UndoIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


@router.post("/bank-transactions/{tx_id}/undo")
def undo(tx_id: int, body: UndoIn, ctx: CompanyCtx = Depends(require("banco.classificar"))):
    """Estorna o lançamento da movimentação; ela volta para pendente e pode ser classificada de novo."""
    rev = banking.undo_transaction(ctx.db, ctx.company_id, ctx.user, _tx(ctx, tx_id), body.reason)
    ctx.db.commit()
    return {"estorno_numero": rev.number}


@router.get("/bank-transactions/purge-preview")
def purge_preview(bank_account_id: int | None = None, ctx: CompanyCtx = Depends(require("banco.classificar"))):
    """O que a exclusão das movimentações do extrato vai fazer (nada é alterado)."""
    return banking.purge_preview(ctx.db, ctx.company_id, bank_account_id)


class PurgeIn(BaseModel):
    bank_account_id: int | None = None
    motivo: str = Field(min_length=5, max_length=300)
    confirmacao: str
    estornar_baixas: bool = False


@router.post("/bank-transactions/purge")
def purge(body: PurgeIn, ctx: CompanyCtx = Depends(require("banco.classificar"))):
    """Exclui as movimentações dos extratos importados, estornando os lançamentos gerados por elas."""
    res = banking.purge_statements(ctx.db, ctx.company_id, ctx.user, body.bank_account_id, body.motivo, body.confirmacao,
                                   body.estornar_baixas)
    ctx.db.commit()
    return res


class BatchApproveIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


@router.post("/bank-transactions/approve-suggestions")
def approve_suggestions(body: BatchApproveIn, ctx: CompanyCtx = Depends(require("banco.classificar"))):
    """Aprova em lote as sugestões existentes. Movimentações sem conta sugerida ou de baixa confiança são recusadas."""
    done, skipped = [], []
    for tx_id in body.ids:
        t = _tx(ctx, tx_id)
        if t.status != TxStatus.PENDENTE or not t.suggested_account_id or t.confidence_level == Confidence.BAIXA:
            skipped.append({"id": t.id, "motivo": "sem sugestão de média/alta confiança ou já tratada"})
            continue
        e = banking.post_transaction(ctx.db, ctx.company_id, ctx.user, t, t.suggested_account_id, t.suggested_cost_center_id, None)
        done.append({"id": t.id, "lancamento_numero": e.number})
    ctx.db.commit()
    return {"aprovadas": done, "ignoradas": skipped}


class IgnoreIn(BaseModel):
    reason: str = Field(min_length=5)


@router.post("/bank-transactions/{tx_id}/ignore")
def ignore(tx_id: int, body: IgnoreIn, ctx: CompanyCtx = Depends(require("banco.classificar"))):
    t = _tx(ctx, tx_id)
    if t.status != TxStatus.PENDENTE:
        raise DomainError("Só movimentações pendentes podem ser desconsideradas.", status_code=409)
    t.status = TxStatus.IGNORADO
    t.ignore_reason = body.reason
    audit(ctx.db, ctx.user, "movimentacao.desconsiderar", "bank_transaction", t.id, company_id=ctx.company_id, after={"motivo": body.reason})
    ctx.db.commit()
    return {"ok": True}


@router.post("/bank-transactions/{tx_id}/restore")
def restore(tx_id: int, ctx: CompanyCtx = Depends(require("banco.classificar"))):
    t = _tx(ctx, tx_id)
    if t.status != TxStatus.IGNORADO:
        raise DomainError("A movimentação não está desconsiderada.", status_code=409)
    t.status = TxStatus.PENDENTE
    t.ignore_reason = None
    audit(ctx.db, ctx.user, "movimentacao.restaurar", "bank_transaction", t.id, company_id=ctx.company_id)
    ctx.db.commit()
    return {"ok": True}


@router.post("/bank-transactions/reclassify")
def reclassify(ctx: CompanyCtx = Depends(require("banco.classificar"))):
    n = banking.reclassify_pending(ctx.db, ctx.company_id)
    ctx.db.commit()
    return {"reclassificadas": n}


# ------------------------------------------------------------------ regras

class RuleIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    match_type: MatchType = MatchType.CONTEM
    pattern: str = Field(min_length=2, max_length=300)
    direction: Direction = Direction.AMBOS
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    account_id: int
    cost_center_id: int | None = None
    nature: TxNature | None = None
    auto_approve: bool = False
    priority: int = 100
    is_active: bool = True


def rule_out(r: ClassificationRule, accs: dict) -> dict:
    a = accs.get(r.account_id)
    return {"id": r.id, "nome": r.name, "tipo": r.match_type.value, "padrao": r.pattern, "direcao": r.direction.value,
            "valor_min": r.min_amount, "valor_max": r.max_amount, "account_id": r.account_id,
            "conta": f"{a.code} - {a.name}" if a else None, "centro_custo_id": r.cost_center_id, "natureza": r.nature.value,
            "automatica": r.auto_approve, "prioridade": r.priority, "ativa": r.is_active, "aplicacoes": r.times_applied}


def _validate_rule(ctx, body: RuleIn) -> TxNature:
    import re
    acc = ctx.db.get(Account, body.account_id)
    if acc is None or acc.company_id != ctx.company_id or not acc.is_analytic:
        raise DomainError("Conta contábil inválida (precisa ser analítica desta empresa).")
    if body.match_type == MatchType.REGEX:
        try:
            re.compile(body.pattern)
        except re.error:
            raise DomainError("Expressão regular inválida.")
    return body.nature or nature_from_account(acc)


@router.get("/rules")
def list_rules(ctx: CompanyCtx = Depends(require("banco.ver"))):
    rules = list(ctx.db.scalars(select(ClassificationRule).where(ClassificationRule.company_id == ctx.company_id)
                                .order_by(ClassificationRule.priority, ClassificationRule.id)))
    accs = {a.id: a for a in ctx.db.scalars(select(Account).where(Account.company_id == ctx.company_id))}
    return [rule_out(r, accs) for r in rules]


@router.post("/rules", status_code=201)
def create_rule(body: RuleIn, ctx: CompanyCtx = Depends(require("banco.regras"))):
    nature = _validate_rule(ctx, body)
    r = ClassificationRule(company_id=ctx.company_id, created_by=ctx.user.id, times_applied=0,
                           **{**body.model_dump(), "nature": nature})
    ctx.db.add(r)
    ctx.db.flush()
    audit(ctx.db, ctx.user, "regra.criar", "classification_rule", r.id, company_id=ctx.company_id, after=snapshot(r))
    banking.reclassify_pending(ctx.db, ctx.company_id)
    ctx.db.commit()
    return {"id": r.id}


@router.put("/rules/{rule_id}")
def update_rule(rule_id: int, body: RuleIn, ctx: CompanyCtx = Depends(require("banco.regras"))):
    r = ctx.db.get(ClassificationRule, rule_id)
    if r is None or r.company_id != ctx.company_id:
        raise HTTPException(404, "Regra não encontrada.")
    nature = _validate_rule(ctx, body)
    before = snapshot(r)
    for k, v in {**body.model_dump(), "nature": nature}.items():
        setattr(r, k, v)
    audit(ctx.db, ctx.user, "regra.alterar", "classification_rule", r.id, company_id=ctx.company_id, before=before, after=snapshot(r))
    banking.reclassify_pending(ctx.db, ctx.company_id)
    ctx.db.commit()
    return {"id": r.id}


# ------------------------------------------------------------------ conciliação

class ReconcileIn(BaseModel):
    transaction_id: int
    line_id: int
    note: str | None = None


@router.get("/bank-accounts/{bank_account_id}/reconciliation")
def recon_summary(bank_account_id: int, start: date | None = None, end: date | None = None,
                  ctx: CompanyCtx = Depends(require("banco.ver"))):
    return reconciliation.summary(ctx.db, ctx.company_id, bank_account_id, start, end)


@router.post("/bank-accounts/{bank_account_id}/reconciliation/auto")
def recon_auto(bank_account_id: int, ctx: CompanyCtx = Depends(require("banco.conciliar"))):
    n = reconciliation.auto_reconcile(ctx.db, ctx.company_id, bank_account_id, ctx.user)
    ctx.db.commit()
    return {"conciliadas": n}


@router.post("/reconciliations", status_code=201)
def recon_manual(body: ReconcileIn, ctx: CompanyCtx = Depends(require("banco.conciliar"))):
    r = reconciliation.reconcile_manual(ctx.db, ctx.company_id, body.transaction_id, body.line_id, ctx.user, body.note)
    ctx.db.commit()
    return {"id": r.id}


class BatchReconcileIn(BaseModel):
    pares: list[ReconcileIn] = Field(min_length=1, max_length=500)


@router.post("/reconciliations/batch", status_code=201)
def recon_batch(body: BatchReconcileIn, ctx: CompanyCtx = Depends(require("banco.conciliar"))):
    """Conciliação em lote: tudo ou nada."""
    for p in body.pares:
        reconciliation.reconcile_manual(ctx.db, ctx.company_id, p.transaction_id, p.line_id, ctx.user, p.note)
    ctx.db.commit()
    return {"conciliadas": len(body.pares)}


@router.delete("/reconciliations/by-transaction/{tx_id}")
def recon_undo(tx_id: int, ctx: CompanyCtx = Depends(require("banco.conciliar"))):
    reconciliation.unreconcile(ctx.db, ctx.company_id, tx_id, ctx.user)
    ctx.db.commit()
    return {"ok": True}
