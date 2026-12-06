"""Folha de pagamento: cálculo dos recibos, fechamento e contabilização.

Rubricas de um recibo (Payslip.items):
  {"codigo", "descricao", "referencia", "tipo": "P" (provento) | "D" (desconto) | "I" (informativo),
   "valor", "grupo": SALARIO | FERIAS | DECIMO | PRO_LABORE | INDENIZACAO, "conta": função contábil (opcional)}
"""
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Account,
    Company,
    ContractType,
    Dependent,
    Employee,
    EmployeeStatus,
    EntryOrigin,
    PayrollRun,
    PayrollSettings,
    Payslip,
    RunKind,
    RunStatus,
    TaxRegime,
    TaxTable,
    TaxTableKind,
    User,
    WorkerKind,
)
from app.services.common import DomainError, audit
from app.services.ledger import LineInput, create_entry, reverse_entry
from app.services.payroll_calc import (
    ZERO,
    add_months,
    avos_in_year,
    full_years,
    inss_employee,
    inss_individual,
    irrf,
    month_bounds,
    notice_days,
    r2,
    rest_days,
    vacation_avos,
    worked_days_in_month,
)

D = Decimal
RUN_LABELS = {
    RunKind.MENSAL: "Folha mensal", RunKind.FERIAS: "Férias", RunKind.DECIMO_PRIMEIRA: "13º salário - 1ª parcela",
    RunKind.DECIMO_SEGUNDA: "13º salário - 2ª parcela", RunKind.RESCISAO: "Rescisão",
}
TERMINATION_TYPES = {
    "SEM_JUSTA_CAUSA": "Dispensa sem justa causa", "PEDIDO_DEMISSAO": "Pedido de demissão", "JUSTA_CAUSA": "Dispensa por justa causa",
    "TERMINO_CONTRATO": "Término de contrato por prazo determinado", "ACORDO": "Acordo entre as partes (art. 484-A da CLT)",
}
EXPENSE = {"SALARIO": "despesa_salarios", "FERIAS": "despesa_ferias", "DECIMO": "despesa_decimo_terceiro",
           "PRO_LABORE": "despesa_pro_labore", "INDENIZACAO": "despesa_salarios"}
PAYABLE = {RunKind.MENSAL: "salarios_pagar", RunKind.FERIAS: "ferias_pagar", RunKind.DECIMO_PRIMEIRA: "decimo_terceiro_pagar",
           RunKind.DECIMO_SEGUNDA: "decimo_terceiro_pagar", RunKind.RESCISAO: "salarios_pagar"}


# ------------------------------------------------------------------ tabelas e configuração

def table_for(db: Session, office_id: int, kind: TaxTableKind, competence: date) -> TaxTable:
    """Tabela vigente na competência: a do escritório prevalece sobre a oficial fornecida com o sistema."""
    rows = db.scalars(select(TaxTable).where(TaxTable.kind == kind, TaxTable.valid_from <= competence,
                                             (TaxTable.office_id == office_id) | (TaxTable.office_id.is_(None)))
                      .order_by(TaxTable.valid_from.desc(), TaxTable.office_id.is_(None))).all()
    if not rows:
        raise DomainError(f"Não há tabela de {kind.value} vigente em {competence:%m/%Y}. Cadastre-a em Folha > Tabelas.",
                          code="tabela_ausente")
    return rows[0]


def settings_for(db: Session, company: Company) -> PayrollSettings:
    s = db.get(PayrollSettings, company.id)
    if s is None:
        simples = company.regime_tributario in (TaxRegime.SIMPLES_NACIONAL, TaxRegime.MEI)
        s = PayrollSettings(company_id=company.id, employer_inss_pct=D("0") if simples else D("20"), rat_pct=D("0"),
                            fap=D("1"), third_parties_pct=D("0"), fgts_pct=D("8"), configured=False)
        db.add(s)
        db.flush()
    return s


def _acc(db: Session, company_id: int, key: str) -> int:
    a = db.scalar(select(Account).where(Account.company_id == company_id, Account.system_key == key))
    if a is None or not a.is_analytic or not a.is_active:
        raise DomainError(f"Vincule a função '{key}' a uma conta analítica ativa no plano de contas.", code="conta_sistema_ausente")
    return a.id


def irrf_dependents(db: Session, employee_id: int) -> int:
    return len(db.scalars(select(Dependent.id).where(Dependent.employee_id == employee_id, Dependent.active.is_(True),
                                                     Dependent.irrf.is_(True))).all())


# ------------------------------------------------------------------ montagem de recibo

class Slip:
    def __init__(self):
        self.items: list[dict] = []
        self.memo: list[str] = []
        self.bases: dict = {}

    def add(self, code, desc, tipo, value, grupo="SALARIO", ref="", conta=None):
        value = r2(value)
        if value == 0:
            return
        self.items.append({"codigo": code, "descricao": desc, "referencia": ref, "tipo": tipo, "valor": str(value),
                           "grupo": grupo, **({"conta": conta} if conta else {})})

    def total(self, tipo) -> Decimal:
        return sum((D(i["valor"]) for i in self.items if i["tipo"] == tipo), ZERO)


def _num(inputs: dict, key: str) -> Decimal:
    try:
        return D(str(inputs.get(key) or "0").replace(",", "."))
    except Exception:
        raise DomainError(f"Valor inválido em '{key}'.")


def _extras(slip: Slip, inputs: dict, grupo: str) -> tuple[Decimal, Decimal, Decimal]:
    """Outros proventos/descontos informados. Devolve o que soma às bases de INSS, IRRF e FGTS."""
    b_inss = b_irrf = b_fgts = ZERO
    for i, p in enumerate(inputs.get("outros_proventos") or []):
        v = r2(_num(p, "valor"))
        if v <= 0:
            continue
        slip.add(f"7{i:02d}", p.get("descricao") or "Outros proventos", "P", v, grupo)
        slip.items[-1]["incidencias"] = {"inss": bool(p.get("inss", True)), "irrf": bool(p.get("irrf", True)),
                                         "fgts": bool(p.get("fgts", True))}
        b_inss += v if p.get("inss", True) else ZERO
        b_irrf += v if p.get("irrf", True) else ZERO
        b_fgts += v if p.get("fgts", True) else ZERO
    for i, p in enumerate(inputs.get("outros_descontos") or []):
        v = r2(_num(p, "valor"))
        if v > 0:
            slip.add(f"8{i:02d}", p.get("descricao") or "Outros descontos", "D", v, grupo)
    return b_inss, b_irrf, b_fgts


def _employer(slip: Slip, s: PayrollSettings, emp: Employee, base_inss: Decimal, base_fgts: Decimal):
    if emp.kind == WorkerKind.SOCIO:
        patronal = r2(base_inss * s.employer_inss_pct / 100)
        fgts = ZERO
    else:
        rate = s.employer_inss_pct + s.rat_pct * s.fap + s.third_parties_pct
        patronal = r2(base_inss * rate / 100)
        fgts_rate = D("2") if emp.contract_type == ContractType.APRENDIZ else s.fgts_pct
        fgts = r2(base_fgts * fgts_rate / 100)
    slip.bases.update({"inss_patronal": str(patronal), "fgts": str(fgts), "base_fgts": str(r2(base_fgts))})
    if fgts:
        slip.add("900", "FGTS do mês (depósito)", "I", fgts)


def _vacation_in_competence(db: Session, emp: Employee, competence: date, exclude_run: int | None = None) -> dict:
    """Férias que caem na competência: dias no mês e INSS já retido no recibo de férias."""
    first, last = month_bounds(competence)
    days, base, inss = 0, ZERO, ZERO
    rows = db.execute(select(PayrollRun, Payslip).join(Payslip, Payslip.run_id == PayrollRun.id).where(
        PayrollRun.company_id == emp.company_id, PayrollRun.kind == RunKind.FERIAS, Payslip.employee_id == emp.id)).all()
    for run, slip in rows:
        if run.id == exclude_run:
            continue
        start = date.fromisoformat(run.params["inicio"])
        end = date.fromordinal(start.toordinal() + int(run.params["dias"]) - 1)
        s, e = max(start, first), min(end, last)
        if e >= s:
            days += (e - s).days + 1
        if run.competence == first:
            base += D(slip.bases.get("base_inss", "0"))
            inss += D(slip.bases.get("inss", "0"))
    return {"dias": min(days, 30), "base_inss": base, "inss": inss}


def calc_monthly(db: Session, run: PayrollRun, emp: Employee, inputs: dict) -> Slip:
    company = db.get(Company, run.company_id)
    s = settings_for(db, company)
    t_inss = table_for(db, company.office_id, TaxTableKind.INSS, run.competence).data
    t_irrf = table_for(db, company.office_id, TaxTableKind.IRRF, run.competence).data
    slip = Slip()
    if emp.kind == WorkerKind.SOCIO:
        days = worked_days_in_month(run.competence, emp.admission_date)
        pl = r2(emp.salary / 30 * days)
        slip.add("010", "Pró-labore", "P", pl, "PRO_LABORE", f"{days} dias")
        b_inss, b_irrf, _ = _extras(slip, inputs, "PRO_LABORE")
        base_inss = pl + b_inss
        inss = inss_individual(base_inss, t_inss)
        slip.add("601", "INSS contribuinte individual", "D", inss, "PRO_LABORE", f"{t_inss.get('aliquota_contribuinte_individual', '11')}%", "inss_recolher")
        ir = irrf(pl + b_irrf, inss, irrf_dependents(db, emp.id), t_irrf)
        slip.add("602", "IRRF", "D", ir["valor"], "PRO_LABORE", f"{ir['aliquota']}%", "irrf_recolher")
        slip.bases.update({"base_inss": str(r2(base_inss)), "inss": str(inss), "base_irrf": str(ir["base"]), "irrf": str(ir["valor"])})
        slip.memo += [f"INSS: {t_inss.get('aliquota_contribuinte_individual', '11')}% sobre {r2(base_inss)} (limitado ao teto)",
                      _irrf_memo(ir)]
        _employer(slip, s, emp, base_inss, ZERO)
        return slip

    vac = _vacation_in_competence(db, emp, run.competence)
    days = worked_days_in_month(run.competence, emp.admission_date) - vac["dias"]
    days = max(days, 0)
    salary = r2(emp.salary / 30 * days)
    slip.add("001", "Salário", "P", salary, ref=f"{days} dias")
    monthly_hours = D(emp.weekly_hours) * 5
    hourly = emp.salary / monthly_hours if monthly_hours else ZERO
    he50, he100 = _num(inputs, "horas_extras_50"), _num(inputs, "horas_extras_100")
    v50, v100 = r2(hourly * D("1.5") * he50), r2(hourly * 2 * he100)
    slip.add("002", "Horas extras 50%", "P", v50, ref=f"{he50} h")
    slip.add("003", "Horas extras 100%", "P", v100, ref=f"{he100} h")
    dsr = ZERO
    if v50 + v100:
        uteis, descanso = rest_days(run.competence, int(_num(inputs, "feriados")))
        dsr = r2((v50 + v100) / uteis * descanso) if uteis else ZERO
        slip.add("004", "DSR sobre horas extras", "P", dsr, ref=f"{descanso}/{uteis}")
        slip.memo.append(f"Hora normal: {r2(emp.salary)} / {monthly_hours} h = {hourly:.4f}; DSR = HE / {uteis} dias úteis x {descanso} dias de descanso")
    faltas = _num(inputs, "faltas_dias")
    v_faltas = r2(emp.salary / 30 * faltas)
    slip.add("501", "Faltas", "D", v_faltas, ref=f"{faltas} dias")
    b_inss, b_irrf, b_fgts = _extras(slip, inputs, "SALARIO")
    base = salary + v50 + v100 + dsr - v_faltas
    base_inss = base + b_inss
    # INSS da competência considera também as férias pagas no mês; desconta o que já foi retido nelas.
    inss_total, memo = inss_employee(base_inss + vac["base_inss"], t_inss)
    inss = max(inss_total - vac["inss"], ZERO)
    slip.add("601", "INSS", "D", inss, ref="progressivo", conta="inss_recolher")
    if vac["base_inss"]:
        slip.memo.append(f"INSS sobre {r2(base_inss + vac['base_inss'])} (salário + férias da competência) = {inss_total}; "
                         f"já retido nas férias: {vac['inss']}")
    slip.memo += ["INSS: " + "; ".join(memo)]
    ir = irrf(base + b_irrf, inss, irrf_dependents(db, emp.id), t_irrf)
    slip.add("602", "IRRF", "D", ir["valor"], ref=f"{ir['aliquota']}%", conta="irrf_recolher")
    slip.memo.append(_irrf_memo(ir))
    vt = _num(inputs, "vale_transporte_custo")
    if vt > 0:
        v = min(r2(salary * D("0.06")), r2(vt))
        slip.add("503", "Vale-transporte (6%)", "D", v, ref="6%", conta="despesa_vale_transporte")
    adiant = r2(_num(inputs, "adiantamento"))
    slip.add("504", "Adiantamento salarial", "D", adiant, conta="adiantamento_empregados")
    slip.bases.update({"base_inss": str(r2(base_inss)), "inss": str(inss), "base_irrf": str(ir["base"]), "irrf": str(ir["valor"])})
    _employer(slip, s, emp, base_inss, base + b_fgts)
    return slip


def _irrf_memo(ir: dict) -> str:
    m = f"IRRF: base {ir['base']} ({ir['metodo']}: {ir['deducao']}), alíquota {ir['aliquota']}%, imposto pela tabela {ir['imposto_tabela']}"
    if ir["reducao"]:
        m += f", redução da Lei 15.270/2025 {ir['reducao']}"
    return m + f" = {ir['valor']}"


def calc_vacation(db: Session, run: PayrollRun, emp: Employee, inputs: dict) -> Slip:
    company = db.get(Company, run.company_id)
    s = settings_for(db, company)
    t_inss = table_for(db, company.office_id, TaxTableKind.INSS, run.competence).data
    t_irrf = table_for(db, company.office_id, TaxTableKind.IRRF, run.competence).data
    p = run.params
    days, abono = int(p["dias"]), int(p.get("abono_dias", 0))
    media = r2(_num(inputs, "media_variaveis"))
    daily = (emp.salary + media) / 30
    slip = Slip()
    ferias = r2(daily * days)
    terco = r2(ferias / 3)
    slip.add("101", "Férias", "P", ferias, "FERIAS", f"{days} dias")
    slip.add("102", "1/3 constitucional de férias", "P", terco, "FERIAS")
    v_abono = r2(daily * abono)
    slip.add("103", "Abono pecuniário", "P", v_abono, "FERIAS", f"{abono} dias")
    slip.add("104", "1/3 sobre abono pecuniário", "P", r2(v_abono / 3), "FERIAS")
    base = ferias + terco
    inss, memo = inss_employee(base, t_inss)
    slip.add("601", "INSS sobre férias", "D", inss, "FERIAS", conta="inss_recolher")
    ir = irrf(base, inss, irrf_dependents(db, emp.id), t_irrf)
    slip.add("602", "IRRF sobre férias", "D", ir["valor"], "FERIAS", f"{ir['aliquota']}%", "irrf_recolher")
    slip.memo += [f"Férias: ({r2(emp.salary)} + média {media}) / 30 x {days} dias; abono pecuniário e seu 1/3 não sofrem INSS, IRRF nem FGTS",
                  "INSS: " + "; ".join(memo), _irrf_memo(ir)]
    slip.bases.update({"base_inss": str(base), "inss": str(inss), "base_irrf": str(ir["base"]), "irrf": str(ir["valor"])})
    _employer(slip, s, emp, base, base)
    return slip


def _first_installment_paid(db: Session, emp: Employee, year: int, exclude_run: int | None = None) -> Decimal:
    rows = db.execute(select(Payslip).join(PayrollRun, PayrollRun.id == Payslip.run_id).where(
        PayrollRun.company_id == emp.company_id, PayrollRun.kind == RunKind.DECIMO_PRIMEIRA,
        PayrollRun.status == RunStatus.FECHADA, Payslip.employee_id == emp.id,
        PayrollRun.competence >= date(year, 1, 1), PayrollRun.competence <= date(year, 12, 31))).scalars().all()
    return sum((D(sl.items[0]["valor"]) for sl in rows if sl.items and sl.run_id != exclude_run), ZERO)


def calc_thirteenth(db: Session, run: PayrollRun, emp: Employee, inputs: dict) -> Slip:
    company = db.get(Company, run.company_id)
    s = settings_for(db, company)
    year = run.competence.year
    media = r2(_num(inputs, "media_variaveis"))
    slip = Slip()
    if run.kind == RunKind.DECIMO_PRIMEIRA:
        avos = avos_in_year(year, emp.admission_date, month_bounds(run.competence)[1])
        v = r2((emp.salary + media) / 12 * avos / 2)
        slip.add("201", "13º salário - 1ª parcela (adiantamento)", "P", v, "DECIMO", f"{avos}/12 x 50%")
        slip.memo.append("1ª parcela: metade do 13º proporcional aos avos até a competência; INSS e IRRF são descontados na 2ª parcela")
        _employer(slip, s, emp, ZERO, v)
        slip.bases.update({"base_inss": "0", "inss": "0"})
        return slip
    t_inss = table_for(db, company.office_id, TaxTableKind.INSS, run.competence).data
    t_irrf = table_for(db, company.office_id, TaxTableKind.IRRF, run.competence).data
    avos = avos_in_year(year, emp.admission_date, date(year, 12, 31))
    total = r2((emp.salary + media) / 12 * avos)
    first = _first_installment_paid(db, emp, year)
    slip.add("202", "13º salário", "P", total, "DECIMO", f"{avos}/12")
    slip.add("203", "Adiantamento do 13º (1ª parcela)", "D", first, "DECIMO", conta="despesa_decimo_terceiro")
    inss, memo = inss_employee(total, t_inss)
    slip.add("601", "INSS sobre 13º", "D", inss, "DECIMO", conta="inss_recolher")
    # 13º: tributação exclusiva, com deduções legais (sem desconto simplificado)
    ir = irrf(total, inss, irrf_dependents(db, emp.id), t_irrf, simplified=False)
    slip.add("602", "IRRF sobre 13º", "D", ir["valor"], "DECIMO", f"{ir['aliquota']}%", "irrf_recolher")
    slip.memo += [f"13º integral: ({r2(emp.salary)} + média {media}) / 12 x {avos} avos", "INSS: " + "; ".join(memo),
                  _irrf_memo(ir) + " (tributação exclusiva)"]
    slip.bases.update({"base_inss": str(total), "inss": str(inss), "base_irrf": str(ir["base"]), "irrf": str(ir["valor"])})
    _employer(slip, s, emp, total, total - first)
    return slip


def vacation_balance(db: Session, emp: Employee, until: date) -> dict:
    """Períodos aquisitivos completos, dias já concedidos e avos do período em curso."""
    complete = full_years(emp.admission_date, until)
    taken = 0
    for run, slip in db.execute(select(PayrollRun, Payslip).join(Payslip, Payslip.run_id == PayrollRun.id).where(
            PayrollRun.company_id == emp.company_id, PayrollRun.kind == RunKind.FERIAS, PayrollRun.status == RunStatus.FECHADA,
            Payslip.employee_id == emp.id)).all():
        taken += int(run.params.get("dias", 0)) + int(run.params.get("abono_dias", 0))
    used_periods = taken // 30
    current_start = add_months(emp.admission_date, 12 * complete)
    return {"periodos_completos": complete, "dias_concedidos": taken, "periodos_vencidos": max(complete - used_periods, 0),
            "inicio_periodo_atual": current_start, "avos_proporcionais": vacation_avos(current_start, until)}


def calc_termination(db: Session, run: PayrollRun, emp: Employee, inputs: dict) -> Slip:
    company = db.get(Company, run.company_id)
    s = settings_for(db, company)
    t_inss = table_for(db, company.office_id, TaxTableKind.INSS, run.competence).data
    t_irrf = table_for(db, company.office_id, TaxTableKind.IRRF, run.competence).data
    p = run.params
    end = date.fromisoformat(p["data_desligamento"])
    tipo = p["tipo"]
    aviso = p.get("aviso", "INDENIZADO")
    media = r2(_num(inputs, "media_variaveis"))
    rem = emp.salary + media
    slip = Slip()
    deps = irrf_dependents(db, emp.id)

    days = worked_days_in_month(run.competence, emp.admission_date, end)
    saldo = r2(emp.salary / 30 * days)
    slip.add("301", "Saldo de salário", "P", saldo, ref=f"{days} dias")
    b_inss, b_irrf, b_fgts = _extras(slip, inputs, "SALARIO")

    # Aviso prévio
    n_aviso = notice_days(emp.admission_date, end)
    projected = end
    aviso_ind = ZERO
    if tipo in ("SEM_JUSTA_CAUSA", "ACORDO") and aviso == "INDENIZADO":
        n = n_aviso if tipo == "SEM_JUSTA_CAUSA" else n_aviso // 2
        aviso_ind = r2(rem / 30 * n)
        slip.add("302", "Aviso prévio indenizado", "P", aviso_ind, "INDENIZACAO", f"{n} dias")
        projected = date.fromordinal(end.toordinal() + n_aviso)  # a projeção conta para 13º e férias
    if tipo == "PEDIDO_DEMISSAO" and aviso == "DESCONTADO":
        slip.add("520", "Aviso prévio não cumprido", "D", r2(emp.salary), "INDENIZACAO", "30 dias")

    # 13º proporcional
    v13 = ZERO
    first = ZERO
    if tipo != "JUSTA_CAUSA":
        until = min(projected, date(end.year, 12, 31))
        avos13 = avos_in_year(end.year, emp.admission_date, until)
        v13 = r2(rem / 12 * avos13)
        slip.add("303", "13º salário proporcional", "P", v13, "DECIMO", f"{avos13}/12")
        first = _first_installment_paid(db, emp, end.year)
        slip.add("304", "Adiantamento do 13º (1ª parcela)", "D", first, "DECIMO", conta="despesa_decimo_terceiro")

    # Férias vencidas e proporcionais (indenizadas: sem INSS, IRRF e FGTS)
    bal = vacation_balance(db, emp, projected)
    venc = int(inputs["periodos_vencidos"]) if inputs.get("periodos_vencidos") not in (None, "") else bal["periodos_vencidos"]
    if venc:
        # Períodos não gozados mais antigos primeiro; vencido o período concessivo (12 meses após o aquisitivo),
        # a indenização é em dobro (art. 137 da CLT).
        complete = bal["periodos_completos"]
        doubled = sum(1 for k in range(complete - venc, complete) if add_months(emp.admission_date, 12 * (k + 2)) <= end)
        simple = venc - doubled
        if simple:
            v = r2(rem * simple)
            slip.add("305", "Férias vencidas indenizadas", "P", v, "FERIAS", f"{simple} período(s)")
            slip.add("306", "1/3 sobre férias vencidas", "P", r2(v / 3), "FERIAS")
        if doubled:
            v = r2(rem * doubled * 2)
            slip.add("309", "Férias vencidas em dobro (art. 137 CLT)", "P", v, "FERIAS", f"{doubled} período(s)")
            slip.add("310", "1/3 sobre férias em dobro", "P", r2(v / 3), "FERIAS")
    if tipo != "JUSTA_CAUSA":
        avos_f = bal["avos_proporcionais"]
        v = r2(rem / 12 * avos_f)
        slip.add("307", "Férias proporcionais indenizadas", "P", v, "FERIAS", f"{avos_f}/12")
        slip.add("308", "1/3 sobre férias proporcionais", "P", r2(v / 3), "FERIAS")

    # INSS e IRRF: saldo de salário e 13º calculados separadamente; verbas indenizatórias não incidem.
    base_sal = saldo + b_inss
    inss_sal, memo = inss_employee(base_sal, t_inss)
    slip.add("601", "INSS sobre saldo de salário", "D", inss_sal, conta="inss_recolher")
    inss13, _ = inss_employee(v13, t_inss)
    slip.add("603", "INSS sobre 13º", "D", inss13, "DECIMO", conta="inss_recolher")
    ir = irrf(saldo + b_irrf, inss_sal, deps, t_irrf)
    slip.add("602", "IRRF sobre saldo de salário", "D", ir["valor"], ref=f"{ir['aliquota']}%", conta="irrf_recolher")
    ir13 = irrf(v13, inss13, deps, t_irrf, simplified=False)
    slip.add("604", "IRRF sobre 13º", "D", ir13["valor"], "DECIMO", f"{ir13['aliquota']}%", "irrf_recolher")

    base_fgts = saldo + b_fgts + aviso_ind + v13
    fgts_rate = D("2") if emp.contract_type == ContractType.APRENDIZ else s.fgts_pct
    fgts_month = r2(base_fgts * fgts_rate / 100)
    saldo_fgts = r2(_num(inputs, "saldo_fgts"))
    multa = ZERO
    if tipo in ("SEM_JUSTA_CAUSA", "ACORDO"):
        pct = D("40") if tipo == "SEM_JUSTA_CAUSA" else D("20")
        multa = r2((saldo_fgts + fgts_month) * pct / 100)
        slip.add("901", f"Multa rescisória do FGTS ({pct}%)", "I", multa, ref="recolhida na guia")
    slip.memo += [
        f"{TERMINATION_TYPES[tipo]}; desligamento em {end:%d/%m/%Y}" + (f"; aviso projetado até {projected:%d/%m/%Y}" if projected != end else ""),
        "INSS (saldo de salário): " + "; ".join(memo), _irrf_memo(ir), _irrf_memo(ir13) + " (13º, tributação exclusiva)",
        f"FGTS do mês rescisório sobre {r2(base_fgts)} (saldo, aviso indenizado e 13º)",
    ]
    if tipo in ("SEM_JUSTA_CAUSA", "ACORDO"):
        slip.memo.append(f"Multa do FGTS sobre saldo informado ({saldo_fgts}) + depósito rescisório ({fgts_month})"
                         + ("" if saldo_fgts else ". ATENÇÃO: informe o saldo do FGTS para fins rescisórios (extrato da Caixa)."))
    slip.bases.update({"base_inss": str(r2(base_sal + v13)), "inss": str(inss_sal + inss13), "base_irrf": str(ir["base"]),
                       "irrf": str(ir["valor"] + ir13["valor"]), "multa_fgts": str(multa)})
    _employer(slip, s, emp, base_sal + v13, base_fgts)
    return slip


CALC = {RunKind.MENSAL: calc_monthly, RunKind.FERIAS: calc_vacation, RunKind.DECIMO_PRIMEIRA: calc_thirteenth,
        RunKind.DECIMO_SEGUNDA: calc_thirteenth, RunKind.RESCISAO: calc_termination}


# ------------------------------------------------------------------ processamento

def eligible_employees(db: Session, run: PayrollRun) -> list[Employee]:
    first, last = month_bounds(run.competence)
    emps = db.scalars(select(Employee).where(Employee.company_id == run.company_id, Employee.admission_date <= last)
                      .order_by(Employee.name)).all()
    out = []
    for e in emps:
        if run.kind in (RunKind.MENSAL,):
            # empregados desligados no mês recebem pela rescisão; sócios/diretores encerrados recebem o pró-labore do
            # mês do término na folha mensal (não há rescisão)
            if e.termination_date and (e.termination_date < first if e.kind == WorkerKind.SOCIO else e.termination_date <= last):
                continue
            out.append(e)
        elif run.kind in (RunKind.DECIMO_PRIMEIRA, RunKind.DECIMO_SEGUNDA):
            if e.kind == WorkerKind.EMPREGADO and not (e.termination_date and e.termination_date <= last):
                out.append(e)
    return out


def _ensure_draft(run: PayrollRun):
    if run.status != RunStatus.RASCUNHO:
        raise DomainError("Cálculo fechado. Reabra-o para alterar.", status_code=409)


def recalc(db: Session, run: PayrollRun, employee_ids: list[int] | None = None) -> None:
    _ensure_draft(run)
    slips = {sl.employee_id: sl for sl in db.scalars(select(Payslip).where(Payslip.run_id == run.id))}
    for emp_id, sl in slips.items():
        if employee_ids and emp_id not in employee_ids:
            continue
        emp = db.get(Employee, emp_id)
        res = CALC[run.kind](db, run, emp, sl.inputs or {})
        sl.items, sl.memo, sl.bases = res.items, res.memo, res.bases
        sl.gross, sl.deductions = r2(res.total("P")), r2(res.total("D"))
        sl.net = r2(sl.gross - sl.deductions)
        if sl.net < 0:
            raise DomainError(f"Líquido negativo para {emp.name}. Revise descontos e lançamentos.")
    db.flush()


def create_run(db: Session, company_id: int, user: User, kind: RunKind, competence: date, payment_date: date,
               params: dict | None = None) -> PayrollRun:
    competence = competence.replace(day=1)
    params = params or {}
    if kind in (RunKind.MENSAL, RunKind.DECIMO_PRIMEIRA, RunKind.DECIMO_SEGUNDA):
        if db.scalar(select(PayrollRun.id).where(PayrollRun.company_id == company_id, PayrollRun.kind == kind,
                                                 PayrollRun.competence == competence)):
            raise DomainError(f"Já existe {RUN_LABELS[kind].lower()} para {competence:%m/%Y}.", status_code=409)
    if kind == RunKind.DECIMO_PRIMEIRA and competence.month == 12:
        raise DomainError("A 1ª parcela do 13º é paga até 30 de novembro.")
    if kind == RunKind.DECIMO_SEGUNDA and competence.month != 12:
        raise DomainError("A 2ª parcela do 13º é da competência de dezembro.")
    emp = None
    if kind in (RunKind.FERIAS, RunKind.RESCISAO):
        emp = db.get(Employee, int(params.get("employee_id") or 0))
        if emp is None or emp.company_id != company_id or emp.kind != WorkerKind.EMPREGADO:
            raise DomainError("Selecione um empregado da empresa.")
        if emp.status == EmployeeStatus.DESLIGADO:
            raise DomainError("Empregado já desligado.")
    if kind == RunKind.FERIAS:
        start = date.fromisoformat(params.get("inicio") or "")
        dias, abono = int(params.get("dias") or 30), int(params.get("abono_dias") or 0)
        if not (5 <= dias <= 30) or not (0 <= abono <= 10) or dias + abono > 30:
            raise DomainError("Gozo entre 5 e 30 dias; abono pecuniário até 10 dias; total até 30.")
        bal = vacation_balance(db, emp, start)
        if bal["periodos_completos"] == 0:
            raise DomainError("O empregado ainda não completou o período aquisitivo de 12 meses.")
        competence = start.replace(day=1)
        params = {"employee_id": emp.id, "inicio": start.isoformat(), "dias": dias, "abono_dias": abono}
    if kind == RunKind.RESCISAO:
        end = date.fromisoformat(params.get("data_desligamento") or "")
        if params.get("tipo") not in TERMINATION_TYPES:
            raise DomainError("Tipo de rescisão inválido.")
        if end < emp.admission_date:
            raise DomainError("Data de desligamento anterior à admissão.")
        if (params.get("aviso") or "INDENIZADO") not in ("INDENIZADO", "TRABALHADO", "DESCONTADO"):
            raise DomainError("Aviso prévio inválido: use INDENIZADO, TRABALHADO ou DESCONTADO.")
        competence = end.replace(day=1)
        params = {"employee_id": emp.id, "data_desligamento": end.isoformat(), "tipo": params["tipo"],
                  "aviso": params.get("aviso") or "INDENIZADO"}
    replicate = bool(params.get("replicar")) and kind == RunKind.MENSAL
    if kind in (RunKind.MENSAL, RunKind.DECIMO_PRIMEIRA, RunKind.DECIMO_SEGUNDA):
        params = {}
    run = PayrollRun(company_id=company_id, kind=kind, competence=competence, payment_date=payment_date,
                     status=RunStatus.RASCUNHO, params=params, created_by=user.id)
    db.add(run)
    db.flush()
    emps = [emp] if emp else eligible_employees(db, run)
    if not emps:
        raise DomainError("Nenhum funcionário elegível para este cálculo.")
    copied: dict = {}
    if replicate:
        from app.services.payroll_import import previous_inputs
        copied = previous_inputs(db, db.get(Company, company_id), competence, emps)
        run.params = {"replicada": {"origem": copied["origem"], "competencia": copied["competencia"],
                                    "funcionarios": len(copied["por_funcionario"]), "avisos": copied["avisos"][:50]}}
    for e in emps:
        db.add(Payslip(run_id=run.id, employee_id=e.id, inputs=(copied.get("por_funcionario") or {}).get(e.id) or {}))
    db.flush()
    recalc(db, run)
    audit(db, user, "folha.criar", "payroll_run", run.id, company_id=company_id,
          after={"tipo": kind.value, "competencia": competence.isoformat(), "funcionarios": len(emps)})
    return run


def set_inputs(db: Session, run: PayrollRun, employee_id: int, inputs: dict, user: User) -> Payslip:
    _ensure_draft(run)
    sl = db.scalar(select(Payslip).where(Payslip.run_id == run.id, Payslip.employee_id == employee_id))
    if sl is None:
        raise DomainError("Funcionário não está neste cálculo.", status_code=404)
    sl.inputs = inputs
    recalc(db, run, [employee_id])
    audit(db, user, "folha.lancamentos", "payroll_run", run.id, company_id=run.company_id, after={"funcionario": employee_id, "lancamentos": inputs})
    return sl


def close_run(db: Session, run: PayrollRun, user: User) -> PayrollRun:
    _ensure_draft(run)
    recalc(db, run)
    slips = db.scalars(select(Payslip).where(Payslip.run_id == run.id)).all()
    cid = run.company_id
    debit: dict[tuple[str, int | None], Decimal] = defaultdict(lambda: ZERO)
    credit: dict[str, Decimal] = defaultdict(lambda: ZERO)
    credit_cc: dict[tuple[str, int | None], Decimal] = defaultdict(lambda: ZERO)
    payable = PAYABLE[run.kind]
    for sl in slips:
        emp = db.get(Employee, sl.employee_id)
        cc = emp.cost_center_id
        for i in sl.items:
            v = D(i["valor"])
            if i["tipo"] == "P":
                debit[(EXPENSE[i["grupo"]], cc)] += v
            elif i["tipo"] == "D":
                key = i.get("conta") or EXPENSE[i["grupo"]]
                if key.startswith("despesa_"):
                    credit_cc[(key, cc)] += v  # recuperação de despesa (VT, adiantamento de 13º, outros)
                else:
                    credit[key] += v
        pay_key = "pro_labore_pagar" if emp.kind == WorkerKind.SOCIO else payable
        credit[pay_key] += D(sl.net)
        patronal, fgts, multa = D(sl.bases.get("inss_patronal", "0")), D(sl.bases.get("fgts", "0")), D(sl.bases.get("multa_fgts", "0"))
        if patronal:
            debit[("despesa_inss", cc)] += patronal
            credit["inss_recolher"] += patronal
        if fgts + multa:
            debit[("despesa_fgts", cc)] += fgts + multa
            credit["fgts_recolher"] += fgts + multa
    lines = []
    for (key, cc), v in debit.items():
        net = v - credit_cc.pop((key, cc), ZERO)
        if net > 0:
            lines.append(LineInput(account_id=_acc(db, cid, key), debit=r2(net), cost_center_id=cc))
        elif net < 0:
            lines.append(LineInput(account_id=_acc(db, cid, key), credit=r2(-net), cost_center_id=cc))
    for (key, cc), v in credit_cc.items():
        if v:
            lines.append(LineInput(account_id=_acc(db, cid, key), credit=r2(v), cost_center_id=cc))
    for key, v in credit.items():
        if v > 0:
            lines.append(LineInput(account_id=_acc(db, cid, key), credit=r2(v)))
    label = RUN_LABELS[run.kind]
    if run.kind in (RunKind.FERIAS, RunKind.RESCISAO):
        label += f" - {db.get(Employee, run.params['employee_id']).name}"
    entry_date = month_bounds(run.competence)[1] if run.kind != RunKind.RESCISAO else date.fromisoformat(run.params["data_desligamento"])
    if run.kind == RunKind.FERIAS:
        entry_date = date.fromisoformat(run.params["inicio"])
    entry = create_entry(db, cid, user, entry_date, f"{label} - competência {run.competence:%m/%Y}", lines, origin=EntryOrigin.FOLHA)
    run.journal_entry_id = entry.id
    run.status = RunStatus.FECHADA
    run.closed_at = datetime.now(timezone.utc)
    if run.kind == RunKind.RESCISAO:
        emp = db.get(Employee, run.params["employee_id"])
        emp.termination_date = date.fromisoformat(run.params["data_desligamento"])
        emp.status = EmployeeStatus.DESLIGADO
        from app.services.employees import add_event
        add_event(db, emp, emp.termination_date, "DESLIGAMENTO", f"{TERMINATION_TYPES[run.params['tipo']]} (rescisão nº {run.id})",
                  {"tipo": run.params["tipo"]}, user)
    db.flush()
    audit(db, user, "folha.fechar", "payroll_run", run.id, company_id=cid, after={"lancamento": entry.number})
    return run


def reopen_run(db: Session, run: PayrollRun, user: User, reason: str) -> PayrollRun:
    if run.status != RunStatus.FECHADA:
        raise DomainError("Cálculo não está fechado.", status_code=409)
    if not reason or len(reason.strip()) < 10:
        raise DomainError("Informe o motivo da reabertura (mínimo 10 caracteres).")
    reverse_entry(db, run.company_id, run.journal_entry_id, user, f"Reabertura da folha: {reason.strip()}")  # o gancho reabre
    audit(db, user, "folha.reabrir", "payroll_run", run.id, company_id=run.company_id, after={"motivo": reason.strip()})
    return run


def on_entry_reversed(db: Session, entry_id: int) -> None:
    run = db.scalar(select(PayrollRun).where(PayrollRun.journal_entry_id == entry_id))
    if run is None:
        return
    run.status = RunStatus.RASCUNHO
    run.journal_entry_id = None
    run.closed_at = None
    if run.kind == RunKind.RESCISAO:
        emp = db.get(Employee, run.params["employee_id"])
        emp.termination_date = None
        emp.status = EmployeeStatus.ATIVO
        from app.services.employees import add_event
        add_event(db, emp, date.today(), "REINTEGRACAO", f"Rescisão nº {run.id} reaberta", {}, None)
    db.flush()
