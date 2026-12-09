import datetime as dt
from decimal import Decimal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.deps import CompanyCtx, current_user, require, require_office
from app.db import get_db
from app.models import (
    ContractType,
    CostCenter,
    Dependent,
    DependentRelation,
    Employee,
    EmployeeEvent,
    EmployeeStatus,
    JournalEntry,
    PayrollRun,
    Payslip,
    RunKind,
    RunStatus,
    TaxTable,
    TaxTableKind,
    User,
    WorkerKind,
)
from app.services import employees as emp_svc
from app.services import payroll
from app.services.common import DomainError, audit, money, only_digits, valid_cpf
from app.services.payroll_calc import r2

router = APIRouter(tags=["folha de pagamento"])
P = "/api/companies/{company_id}"


def mask_cpf(v: str | None) -> str | None:
    return f"***.{v[3:6]}.{v[6:9]}-**" if v else None


def emp_out(db, e: Employee, full: bool = False) -> dict:
    cc = db.get(CostCenter, e.cost_center_id) if e.cost_center_id else None
    out = {"id": e.id, "matricula": e.registration, "tipo": e.kind.value, "nome": e.name, "cpf": mask_cpf(e.cpf),
           "cargo": e.job_title, "cbo": e.cbo, "admissao": e.admission_date, "desligamento": e.termination_date,
           "contrato": e.contract_type.value, "fim_contrato": e.contract_end, "salario": e.salary, "jornada_semanal": e.weekly_hours,
           "centro_custo": {"id": cc.id, "codigo": cc.code, "nome": cc.name} if cc else None, "situacao": e.status.value}
    if full:
        out.update({"pis": e.pis, "nascimento": e.birth_date, "email": e.email, "dados_bancarios": e.bank_info, "observacoes": e.notes,
                    "esocial": e.esocial or {}})
    return out


def _emp(ctx: CompanyCtx, emp_id: int) -> Employee:
    e = ctx.db.get(Employee, emp_id)
    if e is None or e.company_id != ctx.company_id:
        raise DomainError("Funcionário não encontrado.", status_code=404)
    return e


# ------------------------------------------------------------------ funcionários

class EmployeeIn(BaseModel):
    kind: WorkerKind = WorkerKind.EMPREGADO
    registration: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=3, max_length=200)
    cpf: str
    pis: str | None = None
    birth_date: dt.date | None = None
    email: str | None = Field(None, max_length=254)
    admission_date: dt.date
    contract_type: ContractType | None = None
    contract_end: dt.date | None = None
    job_title: str = Field(min_length=2, max_length=120)
    cbo: str | None = None
    salary: Decimal = Field(gt=0)
    weekly_hours: Decimal = Field(Decimal("44"), gt=0, le=44)
    cost_center_id: int | None = None
    bank_info: str | None = Field(None, max_length=300)
    notes: str | None = None


class EmployeeUpdate(BaseModel):
    name: str | None = Field(None, min_length=3, max_length=200)
    pis: str | None = None
    birth_date: dt.date | None = None
    email: str | None = None
    contract_type: ContractType | None = None
    contract_end: dt.date | None = None
    cbo: str | None = None
    weekly_hours: Decimal | None = Field(None, gt=0, le=44)
    cost_center_id: int | None = None
    bank_info: str | None = None
    notes: str | None = None


def _check_cc(ctx, cc_id):
    if cc_id:
        cc = ctx.db.get(CostCenter, cc_id)
        if cc is None or cc.company_id != ctx.company_id:
            raise DomainError("Centro de custo inválido.")


@router.get(P + "/employees")
def list_employees(situacao: str | None = None, q: str | None = None, ctx: CompanyCtx = Depends(require("folha.ver"))):
    stmt = select(Employee).where(Employee.company_id == ctx.company_id)
    if situacao:
        stmt = stmt.where(Employee.status == EmployeeStatus(situacao))
    if q:
        stmt = stmt.where(Employee.name.ilike(f"%{q}%") | (Employee.registration == q))
    return [emp_out(ctx.db, e) for e in ctx.db.scalars(stmt.order_by(Employee.name))]


@router.post(P + "/employees", status_code=201)
def create_employee(body: EmployeeIn, ctx: CompanyCtx = Depends(require("folha.editar"))):
    _check_cc(ctx, body.cost_center_id)
    e = emp_svc.create_employee(ctx.db, ctx.company_id, ctx.user, body.model_dump())
    ctx.db.commit()
    return emp_out(ctx.db, e, True)


@router.get(P + "/employees/{emp_id}")
def get_employee(emp_id: int, ctx: CompanyCtx = Depends(require("folha.ver"))):
    e = _emp(ctx, emp_id)
    deps = ctx.db.scalars(select(Dependent).where(Dependent.employee_id == e.id).order_by(Dependent.id))
    events = ctx.db.scalars(select(EmployeeEvent).where(EmployeeEvent.employee_id == e.id).order_by(EmployeeEvent.date, EmployeeEvent.id))
    out = emp_out(ctx.db, e, True)
    out["dependentes"] = [{"id": d.id, "nome": d.name, "cpf": mask_cpf(d.cpf), "nascimento": d.birth_date, "parentesco": d.relation.value,
                           "irrf": d.irrf, "ativo": d.active} for d in deps]
    out["historico"] = [{"id": v.id, "data": v.date, "tipo": v.kind, "tipo_nome": emp_svc.EVENT_LABELS.get(v.kind, v.kind),
                         "descricao": v.description} for v in events]
    if e.kind == WorkerKind.EMPREGADO:
        bal = payroll.vacation_balance(ctx.db, e, dt.date.today())
        out["ferias"] = {**bal, "inicio_periodo_atual": bal["inicio_periodo_atual"]}
    return out


@router.patch(P + "/employees/{emp_id}")
def update_employee(emp_id: int, body: EmployeeUpdate, ctx: CompanyCtx = Depends(require("folha.editar"))):
    e = _emp(ctx, emp_id)
    data = body.model_dump(exclude_unset=True)
    _check_cc(ctx, data.get("cost_center_id"))
    emp_svc.update_employee(ctx.db, e, ctx.user, data)
    ctx.db.commit()
    return emp_out(ctx.db, e, True)


class ContractChange(BaseModel):
    date: dt.date
    salary: Decimal | None = None
    job_title: str | None = None
    cbo: str | None = None
    reason: str = Field(min_length=3, max_length=300)


@router.post(P + "/employees/{emp_id}/contract-changes")
def contract_change(emp_id: int, body: ContractChange, ctx: CompanyCtx = Depends(require("folha.editar"))):
    e = emp_svc.change_contract(ctx.db, _emp(ctx, emp_id), ctx.user, body.date, body.salary, body.job_title, body.cbo, body.reason)
    ctx.db.commit()
    return emp_out(ctx.db, e, True)


class LeaveIn(BaseModel):
    date: dt.date
    afastado: bool
    reason: str = Field(min_length=3, max_length=300)
    cod_mot_afast: str | None = None  # Tabela 18 do eSocial


@router.post(P + "/employees/{emp_id}/leave")
def leave(emp_id: int, body: LeaveIn, ctx: CompanyCtx = Depends(require("folha.editar"))):
    e = emp_svc.set_leave(ctx.db, _emp(ctx, emp_id), ctx.user, body.date, body.afastado, body.reason,
                           body.cod_mot_afast or None)
    ctx.db.commit()
    return emp_out(ctx.db, e, True)


class DependentIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    cpf: str | None = None
    birth_date: dt.date | None = None
    relation: DependentRelation
    irrf: bool = True
    active: bool = True


def _dep_data(body: DependentIn) -> dict:
    cpf = only_digits(body.cpf) or None
    if cpf and not valid_cpf(cpf):
        raise DomainError("CPF do dependente inválido.")
    return {"name": body.name.strip(), "cpf": cpf, "birth_date": body.birth_date, "relation": body.relation, "irrf": body.irrf,
            "active": body.active}


@router.post(P + "/employees/{emp_id}/dependents", status_code=201)
def add_dependent(emp_id: int, body: DependentIn, ctx: CompanyCtx = Depends(require("folha.editar"))):
    e = _emp(ctx, emp_id)
    d = Dependent(employee_id=e.id, **_dep_data(body))
    ctx.db.add(d)
    ctx.db.flush()
    audit(ctx.db, ctx.user, "dependente.criar", "dependent", d.id, company_id=ctx.company_id, after={"funcionario": e.id, "nome": d.name})
    emp_svc.personal_change(ctx.db, e, ["dependentes"], ctx.user)
    ctx.db.commit()
    return {"id": d.id}


@router.put(P + "/employees/{emp_id}/dependents/{dep_id}")
def update_dependent(emp_id: int, dep_id: int, body: DependentIn, ctx: CompanyCtx = Depends(require("folha.editar"))):
    e = _emp(ctx, emp_id)
    d = ctx.db.get(Dependent, dep_id)
    if d is None or d.employee_id != e.id:
        raise DomainError("Dependente não encontrado.", status_code=404)
    data = _dep_data(body)
    if data["cpf"] is None:  # o CPF não volta ao navegador; em branco = manter o já cadastrado
        data.pop("cpf")
    for k, v in data.items():
        setattr(d, k, v)
    audit(ctx.db, ctx.user, "dependente.editar", "dependent", d.id, company_id=ctx.company_id, after={"funcionario": e.id, "nome": d.name})
    emp_svc.personal_change(ctx.db, e, ["dependentes"], ctx.user)
    ctx.db.commit()
    return {"id": d.id}


# ------------------------------------------------------------------ configuração e tabelas

class SettingsIn(BaseModel):
    employer_inss_pct: Decimal = Field(ge=0, le=30)
    rat_pct: Decimal = Field(ge=0, le=3)
    fap: Decimal = Field(ge=Decimal("0.5"), le=2)
    third_parties_pct: Decimal = Field(ge=0, le=10)
    fgts_pct: Decimal = Field(Decimal("8"), ge=0, le=10)


def settings_out(s) -> dict:
    return {"inss_patronal": s.employer_inss_pct, "rat": s.rat_pct, "fap": s.fap, "terceiros": s.third_parties_pct,
            "fgts": s.fgts_pct, "configurado": s.configured,
            "aliquota_total_patronal": s.employer_inss_pct + s.rat_pct * s.fap + s.third_parties_pct}


@router.get(P + "/payroll-settings")
def get_settings_(ctx: CompanyCtx = Depends(require("folha.ver"))):
    s = payroll.settings_for(ctx.db, ctx.company)
    ctx.db.commit()
    return settings_out(s)


@router.put(P + "/payroll-settings")
def put_settings(body: SettingsIn, ctx: CompanyCtx = Depends(require("folha.tabelas"))):
    s = payroll.settings_for(ctx.db, ctx.company)
    s.employer_inss_pct, s.rat_pct, s.fap = body.employer_inss_pct, body.rat_pct, body.fap
    s.third_parties_pct, s.fgts_pct, s.configured = body.third_parties_pct, body.fgts_pct, True
    audit(ctx.db, ctx.user, "folha.configurar", "payroll_settings", ctx.company_id, company_id=ctx.company_id,
          after={k: str(v) for k, v in body.model_dump().items()})
    ctx.db.commit()
    return settings_out(s)


def table_out(t: TaxTable) -> dict:
    return {"id": t.id, "tipo": t.kind.value, "vigencia": t.valid_from, "dados": t.data, "fonte": t.source,
            "oficial": t.office_id is None}


@router.get("/api/tax-tables")
def list_tables(user: User = Depends(current_user), db=Depends(get_db)):
    rows = db.scalars(select(TaxTable).where((TaxTable.office_id == user.office_id) | TaxTable.office_id.is_(None))
                      .order_by(TaxTable.kind, TaxTable.valid_from.desc()))
    return [table_out(t) for t in rows]


class TableIn(BaseModel):
    kind: TaxTableKind
    valid_from: dt.date
    data: dict
    source: str = Field(min_length=5, max_length=300)


def _validate_table(kind: TaxTableKind, data: dict) -> dict:
    try:
        faixas = data["faixas"]
        if not faixas:
            raise ValueError
        if kind == TaxTableKind.INSS:
            clean = {"faixas": [{"ate": str(money(f["ate"])), "aliquota": str(Decimal(str(f["aliquota"])))} for f in faixas],
                     "teto": str(money(data["teto"])), "salario_minimo": str(money(data["salario_minimo"])),
                     "aliquota_contribuinte_individual": str(Decimal(str(data.get("aliquota_contribuinte_individual", "11"))))}
            limits = [Decimal(f["ate"]) for f in clean["faixas"]]
        else:
            clean = {"faixas": [{"ate": str(money(f["ate"])) if f.get("ate") not in (None, "") else None,
                                 "aliquota": str(Decimal(str(f["aliquota"]))), "deduzir": str(money(f.get("deduzir") or 0))} for f in faixas],
                     "deducao_dependente": str(money(data["deducao_dependente"])),
                     "desconto_simplificado": str(money(data.get("desconto_simplificado") or 0)), "reducao": None}
            if clean["faixas"][-1]["ate"] is not None or any(f["ate"] is None for f in clean["faixas"][:-1]):
                raise ValueError
            limits = [Decimal(f["ate"]) for f in clean["faixas"][:-1]]
            r = data.get("reducao")
            if r:
                clean["reducao"] = {k: str(Decimal(str(r[k]))) for k in ("limite_isencao", "reducao_maxima", "limite_final", "constante", "fator")}
    except (KeyError, ValueError, TypeError, ArithmeticError):
        raise DomainError("Tabela incompleta ou com valores inválidos.")
    if limits != sorted(limits) or len(set(limits)) != len(limits):
        raise DomainError("As faixas devem estar em ordem crescente.")
    return clean


@router.post("/api/tax-tables", status_code=201)
def create_table(body: TableIn, user: User = Depends(require_office("folha.tabelas")), db=Depends(get_db)):
    if db.scalar(select(TaxTable.id).where(TaxTable.office_id == user.office_id, TaxTable.kind == body.kind,
                                           TaxTable.valid_from == body.valid_from)):
        raise DomainError("Já existe tabela do escritório com esta vigência.", status_code=409)
    t = TaxTable(office_id=user.office_id, kind=body.kind, valid_from=body.valid_from.replace(day=1),
                 data=_validate_table(body.kind, body.data), source=body.source.strip(), created_by=user.id)
    db.add(t)
    db.flush()
    audit(db, user, "tabela.criar", "tax_table", t.id, after={"tipo": t.kind.value, "vigencia": t.valid_from.isoformat(), "fonte": t.source, "dados": t.data})
    db.commit()
    return table_out(t)


# ------------------------------------------------------------------ cálculos

def run_out(db, r: PayrollRun, with_slips: bool = False) -> dict:
    slips = db.scalars(select(Payslip).where(Payslip.run_id == r.id)).all()
    entry = db.get(JournalEntry, r.journal_entry_id) if r.journal_entry_id else None
    params = dict(r.params)
    if params.get("employee_id"):
        params["funcionario"] = db.get(Employee, params["employee_id"]).name
    if params.get("tipo"):
        params["tipo_nome"] = payroll.TERMINATION_TYPES.get(params["tipo"])
    out = {"id": r.id, "tipo": r.kind.value, "tipo_nome": payroll.RUN_LABELS[r.kind], "competencia": r.competence,
           "pagamento": r.payment_date, "situacao": r.status.value, "parametros": params,
           "lancamento": entry.number if entry else None, "funcionarios": len(slips),
           "totais": {"proventos": r2(sum((s.gross for s in slips), Decimal(0))), "descontos": r2(sum((s.deductions for s in slips), Decimal(0))),
                      "liquido": r2(sum((s.net for s in slips), Decimal(0))),
                      "inss_patronal": r2(sum((Decimal(s.bases.get("inss_patronal", "0")) for s in slips), Decimal(0))),
                      "fgts": r2(sum((Decimal(s.bases.get("fgts", "0")) + Decimal(s.bases.get("multa_fgts", "0")) for s in slips), Decimal(0))),
                      "inss_empregados": r2(sum((Decimal(s.bases.get("inss", "0")) for s in slips), Decimal(0))),
                      "irrf": r2(sum((Decimal(s.bases.get("irrf", "0")) for s in slips), Decimal(0)))}}
    if with_slips:
        out["recibos"] = []
        for s in sorted(slips, key=lambda s: db.get(Employee, s.employee_id).name):
            e = db.get(Employee, s.employee_id)
            out["recibos"].append({"id": s.id, "funcionario": {"id": e.id, "nome": e.name, "matricula": e.registration, "cargo": e.job_title,
                                                               "tipo": e.kind.value},
                                   "lancamentos": s.inputs, "rubricas": s.items, "proventos": s.gross, "descontos": s.deductions,
                                   "liquido": s.net, "bases": s.bases, "memoria": s.memo})
    return out


def _run(ctx: CompanyCtx, run_id: int) -> PayrollRun:
    r = ctx.db.get(PayrollRun, run_id)
    if r is None or r.company_id != ctx.company_id:
        raise DomainError("Cálculo não encontrado.", status_code=404)
    return r


@router.get(P + "/payroll-runs")
def list_runs(year: int | None = None, ctx: CompanyCtx = Depends(require("folha.ver"))):
    stmt = select(PayrollRun).where(PayrollRun.company_id == ctx.company_id)
    if year:
        stmt = stmt.where(PayrollRun.competence.between(dt.date(year, 1, 1), dt.date(year, 12, 31)))
    return [run_out(ctx.db, r) for r in ctx.db.scalars(stmt.order_by(PayrollRun.competence.desc(), PayrollRun.id.desc()))]


class RunIn(BaseModel):
    kind: RunKind
    competence: dt.date | None = None
    payment_date: dt.date
    params: dict = {}


@router.post(P + "/payroll-runs", status_code=201)
def create_run(body: RunIn, ctx: CompanyCtx = Depends(require("folha.editar"))):
    comp = body.competence or (dt.date.fromisoformat(body.params.get("inicio") or body.params.get("data_desligamento") or "")
                               if body.kind in (RunKind.FERIAS, RunKind.RESCISAO) else None)
    if comp is None:
        raise DomainError("Informe a competência.")
    try:
        r = payroll.create_run(ctx.db, ctx.company_id, ctx.user, body.kind, comp, body.payment_date, body.params)
    except ValueError:
        raise DomainError("Datas inválidas.")
    ctx.db.commit()
    return run_out(ctx.db, r, True)


@router.get(P + "/payroll-runs/{run_id}")
def get_run(run_id: int, ctx: CompanyCtx = Depends(require("folha.ver"))):
    return run_out(ctx.db, _run(ctx, run_id), True)


class InputsIn(BaseModel):
    inputs: dict


@router.put(P + "/payroll-runs/{run_id}/payslips/{emp_id}")
def set_inputs(run_id: int, emp_id: int, body: InputsIn, ctx: CompanyCtx = Depends(require("folha.editar"))):
    allowed = {"horas_extras_50", "horas_extras_100", "feriados", "faltas_dias", "vale_transporte_custo", "adiantamento",
               "outros_proventos", "outros_descontos", "media_variaveis", "saldo_fgts", "periodos_vencidos"}
    bad = set(body.inputs) - allowed
    if bad:
        raise DomainError(f"Campos não reconhecidos: {', '.join(sorted(bad))}.")
    payroll.set_inputs(ctx.db, _run(ctx, run_id), emp_id, body.inputs, ctx.user)
    ctx.db.commit()
    return run_out(ctx.db, _run(ctx, run_id), True)


@router.post(P + "/payroll-runs/{run_id}/recalculate")
def recalculate(run_id: int, ctx: CompanyCtx = Depends(require("folha.editar"))):
    payroll.recalc(ctx.db, _run(ctx, run_id))
    ctx.db.commit()
    return run_out(ctx.db, _run(ctx, run_id), True)


@router.post(P + "/payroll-runs/{run_id}/close")
def close(run_id: int, ctx: CompanyCtx = Depends(require("folha.fechar"))):
    payroll.close_run(ctx.db, _run(ctx, run_id), ctx.user)
    ctx.db.commit()
    return run_out(ctx.db, _run(ctx, run_id), True)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=10, max_length=500)


@router.post(P + "/payroll-runs/{run_id}/reopen")
def reopen(run_id: int, body: ReasonIn, ctx: CompanyCtx = Depends(require("folha.fechar"))):
    payroll.reopen_run(ctx.db, _run(ctx, run_id), ctx.user, body.reason)
    ctx.db.commit()
    return run_out(ctx.db, _run(ctx, run_id), True)


@router.delete(P + "/payroll-runs/{run_id}")
def delete_draft(run_id: int, ctx: CompanyCtx = Depends(require("folha.editar"))):
    """Rascunhos nunca contabilizados podem ser descartados; fechados só por reabertura (estorno)."""
    r = _run(ctx, run_id)
    if r.status != RunStatus.RASCUNHO:
        raise DomainError("Só rascunhos podem ser descartados.", status_code=409)
    from app.models import AuditLog  # noqa: F401
    if ctx.db.scalar(select(AuditLog.id).where(AuditLog.entity == "payroll_run", AuditLog.entity_id == str(r.id),
                                               AuditLog.action == "folha.fechar")):
        raise DomainError("Este cálculo já foi fechado antes; mantenha-o para a trilha de auditoria.", status_code=409)
    for s in ctx.db.scalars(select(Payslip).where(Payslip.run_id == r.id)):
        ctx.db.delete(s)
    ctx.db.flush()  # recibos antes do cálculo (chave estrangeira)
    audit(ctx.db, ctx.user, "folha.descartar", "payroll_run", r.id, company_id=ctx.company_id,
          after={"tipo": r.kind.value, "competencia": r.competence.isoformat()})
    ctx.db.delete(r)
    ctx.db.commit()
    return {"ok": True}


@router.get(P + "/payroll-runs/{run_id}/payslips.pdf")
def payslips_pdf(run_id: int, employee_id: int | None = None, ctx: CompanyCtx = Depends(require("folha.ver"))):
    from app.services.export import payslips_pdf as render

    r = _run(ctx, run_id)
    data = run_out(ctx.db, r, True)
    if employee_id:
        data["recibos"] = [s for s in data["recibos"] if s["funcionario"]["id"] == employee_id]
    c = ctx.company
    pdf = render(data, f"{c.razao_social} - CNPJ {c.cnpj}")
    audit(ctx.db, ctx.user, "folha.recibos", "payroll_run", r.id, company_id=ctx.company_id, after={"funcionario": employee_id})
    ctx.db.commit()
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="recibos-{r.competence:%Y-%m}-{r.id}.pdf"'})
