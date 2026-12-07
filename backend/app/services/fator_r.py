"""Fator R do Simples Nacional (LC 123/2006, art. 18, §§ 5º-J e 5º-M; Resolução CGSN 140/2018, arts. 18 e 26).

Fator R = folha de salários dos 12 meses anteriores ao período de apuração (PA), incluídos encargos
          ÷ receita bruta dos 12 meses anteriores ao PA (RBT12).
Fator R >= 28%: atividades sujeitas ao fator r são tributadas no Anexo III; abaixo disso, no Anexo V.

Folha (por competência): remunerações pagas a pessoas físicas pelo trabalho, incluindo pró-labore e 13º salário,
mais FGTS e contribuição patronal recolhida fora do DAS (a CPP dos Anexos III e V já está no DAS e não entra).
Não entram lucros distribuídos, aluguéis nem valores indenizatórios (aviso prévio indenizado, férias indenizadas, multa
do FGTS). Fontes, nesta ordem: valor informado manualmente; cálculos fechados no sistema; folhas importadas do eSocial.

Receita: valor informado manualmente; NFS-e emitidas e não canceladas (Ambiente Nacional ou XML); ou as contas de
receita bruta da contabilidade (escolha do usuário, porque a empresa pode ter receitas sem NFS-e).

Início de atividade (Res. CGSN 140, art. 26, § 5º): no 1º mês, usa a folha e a receita do próprio PA; nos 11 meses
seguintes, as médias dos meses anteriores (a razão entre as médias é a razão entre as somas).
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from app.models import (
    Account,
    Company,
    DreGroup,
    EntryOrigin,
    FatorRMonth,
    JournalEntry,
    JournalLine,
    NfseDocument,
    PayrollRun,
    Payslip,
    RunStatus,
    User,
)
from app.services import nfse
from app.services.common import DomainError, audit
from app.services.ledger import not_closing

ZERO = Decimal("0")
LIMITE = Decimal("0.28")
FONTES_RECEITA = {"NFSE": "NFS-e emitidas", "CONTABIL": "Contabilidade (receita bruta)"}


def add_months(d: date, n: int) -> date:
    m = d.year * 12 + d.month - 1 + n
    return date(m // 12, m % 12 + 1, 1)


def _r2(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"))


def payroll_months(db: Session, company: Company, first: date, last: date) -> dict[date, dict]:
    """Folha + encargos por competência, com a fonte de cada mês."""
    from app.services.payroll_import import monthly_totals
    out: dict[date, dict] = {}
    runs = db.scalars(select(PayrollRun).where(PayrollRun.company_id == company.id, PayrollRun.status == RunStatus.FECHADA,
                                               PayrollRun.competence >= first, PayrollRun.competence <= last)).all()
    for run in runs:
        k = run.competence.replace(day=1)
        o = out.setdefault(k, {"remuneracao": ZERO, "fgts": ZERO, "cpp": ZERO, "fonte": "SISTEMA"})
        for s in db.scalars(select(Payslip).where(Payslip.run_id == run.id)):
            b = s.bases or {}
            o["remuneracao"] += Decimal(b.get("base_inss") or "0")
            o["fgts"] += Decimal(b.get("fgts") or "0")
            o["cpp"] += Decimal(b.get("inss_patronal") or "0")
    for per, v in monthly_totals(db, company).items():
        k = date(int(per[:4]), int(per[5:7]), 1)
        if first <= k <= last and k not in out:
            out[k] = {"remuneracao": v["remuneracao"], "fgts": v["fgts"], "cpp": ZERO, "fonte": "ESOCIAL"}
    for o in out.values():
        o["total"] = _r2(o["remuneracao"] + o["fgts"] + o["cpp"])
    return out


def accounting_revenue(db: Session, company: Company, first: date, last: date) -> dict[date, Decimal]:
    end = add_months(last, 1)
    month = func.date_trunc(literal_column("'month'"), JournalEntry.date)
    rows = db.execute(
        select(month, func.sum(JournalLine.credit - JournalLine.debit))
        .join(JournalLine, JournalLine.entry_id == JournalEntry.id).join(Account, Account.id == JournalLine.account_id)
        .where(JournalEntry.company_id == company.id, Account.dre_group == DreGroup.RECEITA_BRUTA,
               not_closing(), JournalEntry.date >= first, JournalEntry.date < end)
        .group_by(month)).all()
    return {(m.date() if hasattr(m, "date") else m).replace(day=1): _r2(v or ZERO) for m, v in rows}


def default_source(db: Session, company: Company) -> str:
    has = db.scalar(select(NfseDocument.id).where(NfseDocument.company_id == company.id, NfseDocument.direcao == "EMITIDA").limit(1))
    return "NFSE" if has else "CONTABIL"


class Data:
    """Valores mensais de um intervalo, para calcular vários PAs sem repetir consultas."""

    def __init__(self, db: Session, company: Company, first: date, last: date, fonte: str):
        self.fonte = fonte
        self.folha = payroll_months(db, company, first, last)
        self.receita = (nfse.monthly_revenue(db, company, first, add_months(last, 1) - timedelta(days=1)) if fonte == "NFSE"
                        else accounting_revenue(db, company, first, last))
        self.manual = {m.competence.replace(day=1): m for m in db.scalars(
            select(FatorRMonth).where(FatorRMonth.company_id == company.id, FatorRMonth.competence >= first,
                                      FatorRMonth.competence <= last))}

    def month(self, k: date) -> dict:
        man = self.manual.get(k)
        f = self.folha.get(k)
        if man is not None and man.payroll is not None:
            folha, ffonte = man.payroll, "MANUAL"
        elif f:
            folha, ffonte = f["total"], f["fonte"]
        else:
            folha, ffonte = ZERO, None
        if man is not None and man.revenue is not None:
            rec, rfonte = man.revenue, "MANUAL"
        elif k in self.receita:
            rec, rfonte = self.receita[k], self.fonte
        else:
            rec, rfonte = ZERO, None
        return {"competencia": k, "folha": _r2(folha), "fonte_folha": ffonte, "receita": _r2(rec), "fonte_receita": rfonte,
                "detalhe_folha": {k2: _r2(v) for k2, v in f.items() if k2 in ("remuneracao", "fgts", "cpp")} if f else None,
                "observacao": man.note if man is not None else None}


def _compute(data: Data, company: Company, pa: date) -> dict:
    pa = pa.replace(day=1)
    abertura = company.data_abertura.replace(day=1) if company.data_abertura else None
    avisos = []
    if abertura and pa < abertura:
        raise DomainError("O período de apuração é anterior à abertura da empresa.")
    if abertura and pa == abertura:
        meses = [pa]
        regra = "1º mês de atividade: folha e receita do próprio período de apuração (Res. CGSN 140, art. 26, § 5º, I)."
    elif abertura and add_months(abertura, 12) > pa:
        meses = [add_months(abertura, i) for i in range((pa.year - abertura.year) * 12 + pa.month - abertura.month)]
        regra = (f"Início de atividade: {len(meses)} mês(es) desde a abertura; usa as médias dos meses anteriores ao período "
                 "(Res. CGSN 140, art. 26, § 5º, II).")
    else:
        meses = [add_months(pa, -i) for i in range(12, 0, -1)]
        regra = "Folha e receita dos 12 meses anteriores ao período de apuração."
    rows = [data.month(m) for m in meses]
    folha = sum((r["folha"] for r in rows), ZERO)
    receita = sum((r["receita"] for r in rows), ZERO)
    sem_folha = [r["competencia"].strftime("%m/%Y") for r in rows if r["fonte_folha"] is None]
    sem_receita = [r["competencia"].strftime("%m/%Y") for r in rows if r["fonte_receita"] is None]
    if sem_folha:
        avisos.append(f"Sem folha no sistema, nas folhas importadas do eSocial ou informada para: {', '.join(sem_folha)}. "
                      "Se houve pagamento nesses meses, importe a folha ou informe o valor.")
    if sem_receita:
        avisos.append(f"Sem receita para: {', '.join(sem_receita)}. Se houve faturamento, "
                      + ("importe as NFS-e" if data.fonte == "NFSE" else "confira a contabilidade") + " ou informe o valor.")
    if company.regime_tributario.value != "SIMPLES_NACIONAL":
        avisos.append("A empresa não está cadastrada como optante pelo Simples Nacional: o Fator R só se aplica a optantes.")
    fator = (folha / receita) if receita > 0 else None
    anexo = None if fator is None else ("III" if fator >= LIMITE else "V")
    if receita <= 0:
        avisos.append("Sem receita no período: o Fator R não pode ser calculado.")
    minimo = _r2(receita * LIMITE)
    return {"periodo_apuracao": pa, "regra": regra, "meses": rows, "folha_12": _r2(folha), "receita_12": _r2(receita),
            "fator_r": None if fator is None else (fator * 100).quantize(Decimal("0.01")), "anexo": anexo,
            "folha_minima": minimo, "folha_faltante": max(_r2(minimo - folha), ZERO) if fator is not None else None,
            "fonte_receita": data.fonte, "fonte_receita_nome": FONTES_RECEITA[data.fonte], "avisos": avisos}


def calculate(db: Session, company: Company, pa: date, fonte: str | None = None, history: int = 12) -> dict:
    fonte = fonte or default_source(db, company)
    if fonte not in FONTES_RECEITA:
        raise DomainError("Fonte de receita inválida.")
    pa = pa.replace(day=1)
    first = add_months(pa, -(12 + history))
    data = Data(db, company, first, pa, fonte)
    out = _compute(data, company, pa)
    hist = []
    for i in range(history, 0, -1):
        p = add_months(pa, -i)
        try:
            r = _compute(data, company, p)
        except DomainError:
            continue
        hist.append({"periodo_apuracao": p, "fator_r": r["fator_r"], "anexo": r["anexo"], "folha_12": r["folha_12"],
                     "receita_12": r["receita_12"]})
    out["historico"] = hist + [{"periodo_apuracao": pa, "fator_r": out["fator_r"], "anexo": out["anexo"],
                                "folha_12": out["folha_12"], "receita_12": out["receita_12"]}]
    return out


def set_month(db: Session, company: Company, user: User, competence: date, payroll: Decimal | None, revenue: Decimal | None,
              note: str | None) -> FatorRMonth | None:
    competence = competence.replace(day=1)
    row = db.scalar(select(FatorRMonth).where(FatorRMonth.company_id == company.id, FatorRMonth.competence == competence))
    before = {"folha": str(row.payroll) if row and row.payroll is not None else None,
              "receita": str(row.revenue) if row and row.revenue is not None else None} if row else None
    if payroll is None and revenue is None:
        if row is not None:
            db.delete(row)
        audit(db, user, "fator_r.ajuste", "company", company.id, company_id=company.id, before=before,
              after={"competencia": competence.isoformat(), "removido": True})
        return None
    if (payroll is not None and payroll < 0) or (revenue is not None and revenue < 0):
        raise DomainError("Valores não podem ser negativos.")
    if row is None:
        row = FatorRMonth(company_id=company.id, competence=competence)
        db.add(row)
    row.payroll, row.revenue, row.note, row.updated_by = payroll, revenue, (note or "").strip()[:300] or None, user.id
    audit(db, user, "fator_r.ajuste", "company", company.id, company_id=company.id, before=before,
          after={"competencia": competence.isoformat(), "folha": str(payroll) if payroll is not None else None,
                 "receita": str(revenue) if revenue is not None else None, "observacao": row.note})
    db.flush()
    return row
