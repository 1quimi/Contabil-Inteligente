"""Demonstrações contábeis geradas exclusivamente a partir da escrituração."""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Account,
    AccountType,
    BankTransaction,
    DreGroup,
    EntryOrigin,
    JournalEntry,
    JournalLine,
    Reconciliation,
    ReconMethod,
    TxStatus,
)
from app.services.common import DomainError, money
from app.services.ledger import Movement, movements

ZERO = Decimal("0.00")


def _accounts(db: Session, company_id: int) -> list[Account]:
    return list(db.scalars(select(Account).where(Account.company_id == company_id).order_by(Account.code)))


def _rollup(accounts: list[Account], mv: dict[int, Movement]) -> dict[int, Movement]:
    """Soma os movimentos das analíticas em todas as sintéticas ancestrais."""
    by_id = {a.id: a for a in accounts}
    agg: dict[int, Movement] = {a.id: Movement() for a in accounts}
    for aid, m in mv.items():
        cur = by_id.get(aid)
        while cur is not None:
            t = agg[cur.id]
            t.previous += m.previous
            t.debit += m.debit
            t.credit += m.credit
            cur = by_id.get(cur.parent_id) if cur.parent_id else None
    return agg


def _dc(v: Decimal) -> dict:
    return {"valor": abs(money(v)), "dc": "D" if v > 0 else ("C" if v < 0 else "")}


# ------------------------------------------------------------------ balancete

def trial_balance(db: Session, company_id: int, start: date, end: date, only_with_movement: bool = True) -> dict:
    if start > end:
        raise DomainError("Data inicial maior que a final.")
    accounts = _accounts(db, company_id)
    mv = movements(db, company_id, start, end)
    agg = _rollup(accounts, mv)
    rows = []
    for a in accounts:
        m = agg[a.id]
        if only_with_movement and m.previous == 0 and m.debit == 0 and m.credit == 0:
            continue
        rows.append({
            "account_id": a.id, "codigo": a.code, "nome": a.name, "nivel": a.level, "analitica": a.is_analytic,
            "saldo_anterior": _dc(m.previous), "debitos": money(m.debit), "creditos": money(m.credit), "saldo_atual": _dc(m.current),
        })
    tot_d = sum((m.debit for aid, m in mv.items()), ZERO)
    tot_c = sum((m.credit for aid, m in mv.items()), ZERO)
    prev_sum = sum((m.previous for m in mv.values()), ZERO)
    cur_sum = sum((m.current for m in mv.values()), ZERO)
    return {
        "inicio": start, "fim": end, "linhas": rows,
        "total_debitos": money(tot_d), "total_creditos": money(tot_c),
        "fechado": tot_d == tot_c and prev_sum == 0 and cur_sum == 0,
    }


# ------------------------------------------------------------------ balanço patrimonial

def _natural(acc_type: AccountType, v: Decimal) -> Decimal:
    return money(v if acc_type == AccountType.ATIVO else -v)


def balance_sheet(db: Session, company_id: int, at: date, compare_at: date | None = None, start: date | None = None) -> dict:
    start = start or date(at.year, 1, 1)
    if start > at:
        raise DomainError("Data inicial maior que a data do balanço.")
    accounts = _accounts(db, company_id)
    agg = _rollup(accounts, movements(db, company_id, start, at))
    comp = _rollup(accounts, movements(db, company_id, None, compare_at)) if compare_at else None

    def result_until(d: date | None, aggr) -> Decimal:
        # Resultado ainda não apurado = saldo das contas de resultado (crédito - débito)
        if aggr is None:
            return ZERO
        roots = [a for a in accounts if a.parent_id is None and a.type in (AccountType.RECEITA, AccountType.DESPESA)]
        return money(-sum((aggr[a.id].current for a in roots), ZERO))

    def result_prev(aggr) -> Decimal:
        roots = [a for a in accounts if a.parent_id is None and a.type in (AccountType.RECEITA, AccountType.DESPESA)]
        return money(-sum((aggr[a.id].previous for a in roots), ZERO))

    sections = {}
    for key, types in (("ativo", [AccountType.ATIVO]), ("passivo", [AccountType.PASSIVO, AccountType.PATRIMONIO_LIQUIDO])):
        rows = []
        for a in accounts:
            if a.type not in types:
                continue
            m = agg[a.id]
            c = comp[a.id].current if comp else None
            if m.previous == 0 and m.debit == 0 and m.credit == 0 and (c is None or c == 0) and a.level > 2:
                continue
            rows.append({
                "account_id": a.id, "codigo": a.code, "nome": a.name, "nivel": a.level, "analitica": a.is_analytic,
                "tipo": a.type.value,
                "saldo_anterior": _natural(a.type, m.previous), "debitos": money(m.debit), "creditos": money(m.credit),
                "saldo_atual": _natural(a.type, m.current),
                "comparativo": _natural(a.type, c) if comp else None,
            })
        sections[key] = rows

    res_now = result_until(at, agg)
    res_prev = result_prev(agg)
    res_cmp = result_until(compare_at, comp) if comp else None

    roots = {a.code: a for a in accounts if a.level <= 2}

    def val(code, aggr):
        a = roots.get(code)
        return _natural(a.type, aggr[a.id].current) if a else ZERO

    total_ativo = val("1", agg)
    total_passivo_exigivel = val("2.1", agg) + val("2.2", agg)
    pl = val("2.3", agg) + res_now
    total_passivo = money(val("2", agg) + res_now)
    out = {
        "data": at, "inicio_movimento": start, "data_comparativo": compare_at,
        "ativo": sections["ativo"], "passivo": sections["passivo"],
        "resultado_exercicio": {"saldo_anterior": res_prev, "saldo_atual": res_now, "comparativo": res_cmp},
        "totais": {
            "ativo": total_ativo, "passivo_exigivel": money(total_passivo_exigivel), "patrimonio_liquido": money(pl),
            "passivo_mais_pl": total_passivo,
        },
        "fechado": total_ativo == total_passivo,
        "diferenca": money(total_ativo - total_passivo),
    }
    if comp:
        ta = val("1", comp)
        tp = money(val("2", comp) + res_cmp)
        out["totais_comparativo"] = {"ativo": ta, "passivo_mais_pl": tp}
        out["fechado_comparativo"] = ta == tp
    return out


# ------------------------------------------------------------------ DRE

DRE_LAYOUT = [
    ("RECEITA_BRUTA", "Receita operacional bruta"),
    ("DEDUCOES", "(-) Deduções da receita bruta"),
    ("=RECEITA_LIQUIDA", "Receita operacional líquida"),
    ("CUSTOS", "(-) Custos das vendas e serviços"),
    ("=LUCRO_BRUTO", "Resultado bruto"),
    ("DESPESAS_OPERACIONAIS", "(-) Despesas operacionais"),
    ("OUTRAS_RECEITAS", "(+) Outras receitas operacionais"),
    ("OUTRAS_DESPESAS", "(-) Outras despesas operacionais"),
    ("=RESULTADO_ANTES_FINANCEIRO", "Resultado antes do resultado financeiro"),
    ("RECEITAS_FINANCEIRAS", "(+) Receitas financeiras"),
    ("DESPESAS_FINANCEIRAS", "(-) Despesas financeiras"),
    ("=RESULTADO_ANTES_IR", "Resultado antes dos tributos sobre o lucro"),
    ("IRPJ_CSLL", "(-) IRPJ e CSLL"),
    ("=RESULTADO_LIQUIDO", "Resultado líquido do período"),
]

SUBTOTALS = {
    "RECEITA_LIQUIDA": ["RECEITA_BRUTA", "DEDUCOES"],
    "LUCRO_BRUTO": ["RECEITA_LIQUIDA", "CUSTOS"],
    "RESULTADO_ANTES_FINANCEIRO": ["LUCRO_BRUTO", "DESPESAS_OPERACIONAIS", "OUTRAS_RECEITAS", "OUTRAS_DESPESAS"],
    "RESULTADO_ANTES_IR": ["RESULTADO_ANTES_FINANCEIRO", "RECEITAS_FINANCEIRAS", "DESPESAS_FINANCEIRAS"],
    "RESULTADO_LIQUIDO": ["RESULTADO_ANTES_IR", "IRPJ_CSLL"],
}


def _dre_values(db, company_id, start, end, accounts):
    mv = movements(db, company_id, start, end, exclude_closing=True)
    agg = _rollup(accounts, mv)
    # Contribuição para o resultado: crédito - débito do período
    return {a.id: money(agg[a.id].credit - agg[a.id].debit) for a in accounts}


def income_statement(db: Session, company_id: int, start: date, end: date,
                     compare_start: date | None = None, compare_end: date | None = None) -> dict:
    if start > end:
        raise DomainError("Data inicial maior que a final.")
    accounts = [a for a in _accounts(db, company_id) if a.type in (AccountType.RECEITA, AccountType.DESPESA)]
    cur = _dre_values(db, company_id, start, end, accounts)
    cmp_ = _dre_values(db, company_id, compare_start, compare_end, accounts) if compare_start and compare_end else None
    unmapped = [a for a in accounts if a.is_analytic and a.dre_group is None and cur[a.id] != 0]
    if unmapped:
        raise DomainError(
            "Contas de resultado com movimento sem grupo da DRE: "
            + ", ".join(f"{a.code} - {a.name}" for a in unmapped) + ". Defina o grupo no plano de contas.",
            code="dre_grupo_ausente",
        )
    group_vals: dict[str, Decimal] = {}
    group_cmp: dict[str, Decimal] = {}
    detail: dict[str, list] = {}
    for g in DreGroup:
        # Topo do grupo: contas cujo pai não pertence ao mesmo grupo
        members = [a for a in accounts if a.dre_group == g]
        ids = {a.id for a in members}
        tops = [a for a in members if a.parent_id not in ids]
        group_vals[g.value] = money(sum((cur[a.id] for a in tops), ZERO))
        group_cmp[g.value] = money(sum((cmp_[a.id] for a in tops), ZERO)) if cmp_ else None
        detail[g.value] = [
            {"account_id": a.id, "codigo": a.code, "nome": a.name, "nivel": a.level, "analitica": a.is_analytic,
             "valor": cur[a.id], "comparativo": cmp_[a.id] if cmp_ else None}
            for a in members if a.id not in {t.id for t in tops} and (cur[a.id] != 0 or (cmp_ and cmp_[a.id] != 0))
        ]
    for name, parts in SUBTOTALS.items():
        group_vals[name] = money(sum((group_vals[p] for p in parts), ZERO))
        if cmp_:
            group_cmp[name] = money(sum((group_cmp[p] for p in parts), ZERO))
    lines = []
    for key, label in DRE_LAYOUT:
        k = key.lstrip("=")
        lines.append({"chave": k, "descricao": label, "subtotal": key.startswith("="), "valor": group_vals[k],
                      "comparativo": group_cmp.get(k) if cmp_ else None, "contas": detail.get(k, [])})
    receita = group_vals["RECEITA_LIQUIDA"]
    return {
        "inicio": start, "fim": end, "comparativo_inicio": compare_start, "comparativo_fim": compare_end,
        "linhas": lines, "resultado_liquido": group_vals["RESULTADO_LIQUIDO"],
        "margem_liquida": (group_vals["RESULTADO_LIQUIDO"] / receita * 100).quantize(Decimal("0.01")) if receita else None,
    }


# ------------------------------------------------------------------ Diário e Razão

ORIGIN_LABELS = {
    "MANUAL": "Manual", "BANCO": "Extrato bancário (OFX)", "ESTORNO": "Estorno", "ENCERRAMENTO": "Encerramento",
    "RATEIO": "Rateio", "FINANCEIRO": "Financeiro", "FOLHA": "Folha de pagamento",
}


def journal_book(db: Session, company_id: int, start: date, end: date) -> list[dict]:
    """Livro Diário: todos os lançamentos do período, de qualquer origem (manuais, gerados pelo extrato,
    conciliados, financeiro, folha, estornos e encerramento), em ordem cronológica."""
    entries = list(db.scalars(
        select(JournalEntry).options(selectinload(JournalEntry.lines).selectinload(JournalLine.account))
        .where(JournalEntry.company_id == company_id, JournalEntry.date.between(start, end))
        .order_by(JournalEntry.date, JournalEntry.number)
    ))
    recs: dict[int, set] = {}
    for entry_id, method in db.execute(
        select(JournalLine.entry_id, Reconciliation.method).join(Reconciliation, Reconciliation.journal_line_id == JournalLine.id)
        .where(JournalLine.entry_id.in_([e.id for e in entries] or [0]))
    ):
        recs.setdefault(entry_id, set()).add(method)
    return [{
        "id": e.id, "numero": e.number, "data": e.date, "historico": e.history, "origem": e.origin.value,
        "origem_descricao": ORIGIN_LABELS.get(e.origin.value, e.origin.value),
        "bancario": e.origin == EntryOrigin.BANCO or e.id in recs,
        "conciliado": any(m != ReconMethod.GERADO for m in recs.get(e.id, ())),
        "status": e.status.value, "total": e.total, "documento": e.document, "estorno_de": e.reversal_of_id,
        "partidas": [{"codigo": l.account.code, "conta": l.account.name, "debito": l.debit, "credito": l.credit,
                      "centro_custo_id": l.cost_center_id} for l in e.lines],
    } for e in entries]


def journal_pending_bank(db: Session, company_id: int, start: date, end: date) -> dict:
    """Movimentações importadas do extrato que ainda não viraram lançamento (por isso ainda não estão no Diário)."""
    count, total = db.execute(
        select(func.count(), func.coalesce(func.sum(func.abs(BankTransaction.amount)), 0))
        .where(BankTransaction.company_id == company_id, BankTransaction.status == TxStatus.PENDENTE,
               BankTransaction.date.between(start, end))
    ).one()
    return {"pendentes": count, "valor": money(Decimal(total))}


def general_ledger(db: Session, company_id: int, account_id: int, start: date, end: date,
                   hide_reversed: bool = False) -> dict:
    """Razão da conta (e subcontas). hide_reversed omite os lançamentos estornados dentro do período junto com os seus
    estornos: o par soma zero, então o saldo de cada linha restante e o saldo final não mudam."""
    acc = db.get(Account, account_id)
    if acc is None or acc.company_id != company_id:
        raise DomainError("Conta não encontrada.", status_code=404)
    accounts = _accounts(db, company_id)
    children: dict[int | None, list[int]] = {}
    for a in accounts:
        children.setdefault(a.parent_id, []).append(a.id)
    ids, stack = set(), [acc.id]
    while stack:
        x = stack.pop()
        ids.add(x)
        stack.extend(children.get(x, []))
    mv = movements(db, company_id, start, end)
    previous = money(sum((m.previous for aid, m in mv.items() if aid in ids), ZERO))
    rows = db.execute(
        select(JournalLine, JournalEntry, Account)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .join(Account, Account.id == JournalLine.account_id)
        .where(JournalLine.account_id.in_(ids), JournalEntry.date.between(start, end))
        .order_by(JournalEntry.date, JournalEntry.number, JournalLine.id)
    ).all()
    hidden: set[int] = set()
    if hide_reversed:
        from app.services.statements import netted_reversals
        hidden = netted_reversals(db, company_id, start, end)
    bal = previous
    out = []
    omitted = 0
    for l, e, a in rows:
        if e.id in hidden:
            omitted += 1
            continue
        bal += l.debit - l.credit
        reversal = e.origin == EntryOrigin.ESTORNO
        out.append({"data": e.date, "lancamento": e.number, "entry_id": e.id,
                    "historico": e.history if reversal else (l.history or e.history),
                    "conta": a.code, "debito": l.debit, "credito": l.credit, "saldo": _dc(bal), "status": e.status.value,
                    "estorno": reversal})
    return {"conta": {"id": acc.id, "codigo": acc.code, "nome": acc.name}, "inicio": start, "fim": end,
            "saldo_anterior": _dc(previous), "movimentos": out, "saldo_final": _dc(bal), "omitidos": omitted}


def month_range(year: int, month: int) -> tuple[date, date]:
    start = date(year, month, 1)
    end = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    return start, end
