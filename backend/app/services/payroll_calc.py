"""Cálculos de folha (funções puras, sem banco): INSS, IRRF, FGTS, avos, aviso prévio e datas.

As tabelas legais chegam como dicionários (TaxTable.data), versionadas por competência:

INSS: {"faixas": [{"ate": "1621.00", "aliquota": "7.5"}, ...], "teto": "8475.55",
       "salario_minimo": "1621.00", "aliquota_contribuinte_individual": "11"}
IRRF: {"faixas": [{"ate": "2428.80", "aliquota": "0", "deduzir": "0"}, ..., {"ate": null, ...}],
       "deducao_dependente": "189.59", "desconto_simplificado": "607.20",
       "reducao": {"limite_isencao": "5000.00", "reducao_maxima": "312.89", "limite_final": "7350.00",
                   "constante": "978.62", "fator": "0.133145"} | null}
"""
from calendar import monthrange
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0.00")
D = Decimal


def r2(v) -> Decimal:
    return D(v).quantize(D("0.01"), rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ INSS

def inss_employee(base: Decimal, table: dict) -> tuple[Decimal, list[str]]:
    """Contribuição progressiva do segurado empregado: cada faixa só incide sobre a parte do salário nela."""
    base = max(D(base), ZERO)
    teto = D(table["teto"])
    capped = min(base, teto)
    total = D("0")
    lower = D("0")
    memo = []
    for f in table["faixas"]:
        upper = D(f["ate"])
        if capped <= lower:
            break
        part = min(capped, upper) - lower
        v = part * D(f["aliquota"]) / 100
        total += v
        memo.append(f"{f['aliquota']}% sobre {r2(part)} = {r2(v)}")
        lower = upper
    if base > teto:
        memo.append(f"Base limitada ao teto de {teto}")
    return r2(total), memo


def inss_individual(base: Decimal, table: dict) -> Decimal:
    """Contribuinte individual (pró-labore): alíquota única sobre a remuneração, limitada ao teto."""
    rate = D(table.get("aliquota_contribuinte_individual", "11"))
    return r2(min(max(D(base), ZERO), D(table["teto"])) * rate / 100)


# ------------------------------------------------------------------ IRRF

def irrf(gross_taxable: Decimal, inss: Decimal, dependents: int, table: dict, *, simplified: bool = True,
         other_deductions: Decimal = ZERO) -> dict:
    """IRRF mensal pela tabela progressiva.

    Base = rendimento tributável - deduções legais (INSS, dependentes, pensão) ou, se mais vantajoso e permitido,
    o desconto simplificado mensal. Depois aplica a redução da Lei 15.270/2025 (quando prevista na tabela),
    calculada sobre o rendimento tributável bruto do mês.
    """
    gross = max(D(gross_taxable), ZERO)
    legal = D(inss) + D(table["deducao_dependente"]) * dependents + D(other_deductions)
    deduction, method = legal, "deduções legais"
    if simplified and D(table.get("desconto_simplificado", "0")) > legal:
        deduction, method = D(table["desconto_simplificado"]), "desconto simplificado"
    base = r2(max(gross - deduction, ZERO))
    tax = ZERO
    rate = D("0")
    for f in table["faixas"]:
        if f["ate"] is None or base <= D(f["ate"]):
            rate = D(f["aliquota"])
            tax = r2(max(base * rate / 100 - D(f["deduzir"]), ZERO))
            break
    reduction = ZERO
    red = table.get("reducao")
    if red and tax > 0:
        if gross <= D(red["limite_isencao"]):
            reduction = min(tax, D(red["reducao_maxima"]))
        elif gross <= D(red["limite_final"]):
            reduction = min(tax, max(r2(D(red["constante"]) - D(red["fator"]) * gross), ZERO))
    value = r2(tax - reduction)
    return {"base": base, "deducao": r2(deduction), "metodo": method, "aliquota": rate, "imposto_tabela": tax,
            "reducao": r2(reduction), "valor": value}


# ------------------------------------------------------------------ datas e proporcionalidades

def month_bounds(competence: date) -> tuple[date, date]:
    first = competence.replace(day=1)
    return first, first.replace(day=monthrange(first.year, first.month)[1])


def worked_days_in_month(competence: date, admission: date, termination: date | None = None) -> int:
    """Dias de salário no mês comercial de 30 dias."""
    first, last = month_bounds(competence)
    start = max(first, admission)
    end = min(last, termination) if termination else last
    if end < start:
        return 0
    if start == first and end == last:
        return 30
    if end == last:  # admitido no mês
        return max(0, 30 - start.day + 1)
    if start == first:  # desligado no mês
        return min(end.day, 30)
    return (end - start).days + 1


def rest_days(competence: date, holidays: int = 0) -> tuple[int, int]:
    """(dias úteis, dias de descanso) do mês: domingos e feriados informados são descanso."""
    first, last = month_bounds(competence)
    sundays = sum(1 for i in range(last.day) if (first + timedelta(days=i)).weekday() == 6)
    rest = sundays + holidays
    return last.day - rest, rest


def avos_in_year(year: int, admission: date, until: date) -> int:
    """Avos de 13º: meses do ano com 15 dias ou mais de trabalho até `until`."""
    n = 0
    for m in range(1, 13):
        first = date(year, m, 1)
        last = first.replace(day=monthrange(year, m)[1])
        start, end = max(first, admission), min(last, until)
        if end >= start and (end - start).days + 1 >= 15:
            n += 1
    return n


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, monthrange(y, m)[1]))


def full_years(start: date, end: date) -> int:
    y = end.year - start.year - ((end.month, end.day) < (start.month, start.day))
    return max(y, 0)


def vacation_avos(period_start: date, until: date) -> int:
    """Avos de férias proporcionais: meses (ou fração de 15 dias ou mais) desde o início do período aquisitivo."""
    n, cur = 0, period_start
    while True:
        nxt = add_months(cur, 1)
        if nxt - timedelta(days=1) <= until:
            n += 1
            cur = nxt
            continue
        if (until - cur).days + 1 >= 15:
            n += 1
        return min(n, 12)


def notice_days(admission: date, termination: date) -> int:
    """Aviso prévio proporcional (Lei 12.506/2011): 30 dias + 3 por ano completo, até 90."""
    return min(30 + 3 * full_years(admission, termination), 90)
