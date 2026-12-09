"""DFC (método direto), DMPL e DLPA geradas da escrituração."""
from collections import OrderedDict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.models import Account, AccountType, DfcGroup, EntryOrigin, JournalEntry, JournalLine
from app.services.common import DomainError, money
from app.services.finance import cash_account_ids
from app.services.ledger import closing_entry_ids, movements

ZERO = Decimal("0.00")
DFC_LABELS = {
    DfcGroup.OPERACIONAL: "Fluxo de caixa das atividades operacionais",
    DfcGroup.INVESTIMENTO: "Fluxo de caixa das atividades de investimento",
    DfcGroup.FINANCIAMENTO: "Fluxo de caixa das atividades de financiamento",
}


def _accounts(db, company_id):
    return {a.id: a for a in db.scalars(select(Account).where(Account.company_id == company_id))}


def _dfc_group(acc: Account, by_id: dict) -> DfcGroup:
    cur = acc
    while cur is not None:
        if cur.dfc_group:
            return cur.dfc_group
        cur = by_id.get(cur.parent_id)
    return DfcGroup.OPERACIONAL


def _category(acc: Account, by_id: dict) -> Account:
    """Agrupador da linha da DFC: ancestral de nível 3 (ou a própria conta, se mais rasa)."""
    cur = acc
    while cur.level > 3 and cur.parent_id:
        cur = by_id[cur.parent_id]
    return cur


def netted_reversals(db: Session, company_id: int, start: date, end: date) -> set[int]:
    """Lançamentos estornados dentro do próprio período, com seus estornos: somam zero e não representam fluxo."""
    Rev = aliased(JournalEntry)
    rows = db.execute(
        select(JournalEntry.id, Rev.id).join(Rev, Rev.id == JournalEntry.reversed_by_id)
        .where(JournalEntry.company_id == company_id, JournalEntry.date.between(start, end), Rev.date.between(start, end))
    ).all()
    return {i for pair in rows for i in pair}


def _entries_with_lines(db, company_id, start, end, account_filter):
    rows = db.execute(
        select(JournalEntry, JournalLine)
        .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
        .where(JournalEntry.company_id == company_id, JournalEntry.date.between(start, end),
               JournalEntry.id.in_(select(JournalLine.entry_id).where(account_filter)))
        .order_by(JournalEntry.date, JournalEntry.number, JournalLine.id)
    ).all()
    skip = netted_reversals(db, company_id, start, end)
    out: OrderedDict[int, tuple[JournalEntry, list[JournalLine]]] = OrderedDict()
    for e, l in rows:
        if e.id in skip:
            continue
        out.setdefault(e.id, (e, []))[1].append(l)
    return out.values()


def cash_flow_statement(db: Session, company_id: int, start: date, end: date) -> dict:
    if start > end:
        raise DomainError("Data inicial maior que a final.")
    by_id = _accounts(db, company_id)
    cash = set(cash_account_ids(db, company_id))
    mv = movements(db, company_id, start, end)
    opening = money(sum((m.previous for a, m in mv.items() if a in cash), ZERO))
    closing = money(sum((m.current for a, m in mv.items() if a in cash), ZERO))
    groups: dict[DfcGroup, OrderedDict] = {g: OrderedDict() for g in DfcGroup}
    for entry, lines in _entries_with_lines(db, company_id, start, end, JournalLine.account_id.in_(cash)):
        for l in lines:
            if l.account_id in cash:
                continue  # transferências entre disponibilidades não são fluxo
            acc = by_id[l.account_id]
            g = _dfc_group(acc, by_id)
            cat = _category(acc, by_id)
            v = l.credit - l.debit  # crédito na contrapartida = entrada de caixa
            row = groups[g].setdefault(cat.id, {"codigo": cat.code, "descricao": cat.name, "entradas": ZERO, "saidas": ZERO})
            if v > 0:
                row["entradas"] += v
            else:
                row["saidas"] += -v
    sections = []
    net = ZERO
    for g in DfcGroup:
        items = []
        sub = ZERO
        for r in sorted(groups[g].values(), key=lambda r: r["codigo"]):
            val = r["entradas"] - r["saidas"]
            sub += val
            items.append({"codigo": r["codigo"], "descricao": r["descricao"], "entradas": money(r["entradas"]),
                          "saidas": money(r["saidas"]), "valor": money(val)})
        net += sub
        sections.append({"atividade": g.value, "descricao": DFC_LABELS[g], "linhas": items, "total": money(sub)})
    return {
        "inicio": start, "fim": end, "metodo": "direto", "atividades": sections,
        "variacao_liquida": money(net), "saldo_inicial": opening, "saldo_final": closing,
        "confere": money(opening + net) == closing,
    }


# ------------------------------------------------------------------ DMPL / DLPA

def _pl_columns(by_id: dict) -> tuple[Account, list[Account]]:
    pl_roots = [a for a in by_id.values() if a.type == AccountType.PATRIMONIO_LIQUIDO
                and (a.parent_id is None or by_id[a.parent_id].type != AccountType.PATRIMONIO_LIQUIDO)]
    if len(pl_roots) != 1:
        raise DomainError("O plano de contas deve ter um único grupo de Patrimônio Líquido.")
    root = pl_roots[0]
    cols = sorted([a for a in by_id.values() if a.parent_id == root.id], key=lambda a: a.code)
    return root, cols


def _column_of(acc: Account, cols: dict[int, Account], by_id: dict) -> int | None:
    cur = acc
    while cur is not None:
        if cur.id in cols:
            return cur.id
        cur = by_id.get(cur.parent_id)
    return None


def equity_statement(db: Session, company_id: int, start: date, end: date) -> dict:
    if start > end:
        raise DomainError("Data inicial maior que a final.")
    by_id = _accounts(db, company_id)
    root, cols_list = _pl_columns(by_id)
    cols = {c.id: c for c in cols_list}
    RES = "resultado"
    result_ids = {a.id for a in by_id.values() if a.type in (AccountType.RECEITA, AccountType.DESPESA)}
    keys = {a.system_key: a.id for a in by_id.values() if a.system_key}

    def balances(until: date | None) -> dict:
        out = {c: ZERO for c in cols}
        out[RES] = ZERO
        if until is None:
            return out
        for aid, m in movements(db, company_id, None, until).items():
            acc = by_id[aid]
            if aid in result_ids:
                out[RES] -= m.current
            else:
                c = _column_of(acc, cols, by_id)
                if c:
                    out[c] -= m.current  # saldo credor positivo
        return {k: money(v) for k, v in out.items()}

    opening = balances(start - timedelta(days=1))
    closing = balances(end)
    rows: OrderedDict[str, dict] = OrderedDict()

    def add(label, col, v):
        r = rows.setdefault(label, {c: ZERO for c in list(cols) + [RES]})
        r[col] += v

    # Resultado do período (sem os lançamentos de encerramento)
    res_mv = movements(db, company_id, start, end, exclude_closing=True)
    period_result = money(sum((m.credit - m.debit for aid, m in res_mv.items() if aid in result_ids), ZERO))
    add("Resultado líquido do período", RES, period_result)

    pl_accounts = [a.id for a in by_id.values() if _column_of(a, cols, by_id)]
    closing_ids = closing_entry_ids(db, company_id)  # encerramento e os estornos dele
    cash = set()
    try:
        cash = set(cash_account_ids(db, company_id))
    except DomainError:
        pass
    for entry, lines in _entries_with_lines(db, company_id, start, end, JournalLine.account_id.in_(pl_accounts or [0])):
        deltas: dict = {}
        others = []
        for l in lines:
            acc = by_id[l.account_id]
            c = _column_of(acc, cols, by_id)
            if c:
                deltas[c] = deltas.get(c, ZERO) + l.credit - l.debit
            elif l.account_id in result_ids:
                if entry.id in closing_ids:
                    deltas[RES] = deltas.get(RES, ZERO) + l.credit - l.debit
            else:
                others.append(acc)
        if entry.id in closing_ids:
            label = "Apuração e transferência do resultado do exercício"
        elif any(a.id == keys.get("lucros_distribuir") for a in others) or (
                others and all(a.id in cash for a in others) and all(
                    v < 0 for c, v in deltas.items() if c != RES)):
            label = "Distribuição de lucros e devoluções aos sócios"
        elif not others:
            label = "Constituição de reservas e transferências entre contas do PL"
        elif all(v > 0 for v in deltas.values()):
            label = "Integralização e aumento de capital / aportes"
        else:
            label = "Outras movimentações do patrimônio líquido"
        for c, v in deltas.items():
            add(label, c, v)

    columns = [{"id": c.id, "codigo": c.code, "nome": c.name} for c in cols_list] + [{"id": RES, "codigo": "", "nome": "Resultado do exercício (não apurado)"}]
    col_ids = [c["id"] for c in columns]
    computed = {c: opening[c] + sum((r[c] for r in rows.values()), ZERO) for c in col_ids}
    # Remove colunas sem saldo nem movimento
    used = [c for c in col_ids if opening[c] or closing[c] or any(r[c] for r in rows.values())]
    columns = [c for c in columns if c["id"] in used]

    def fmt(d):
        vals = {str(c): money(d[c]) for c in used}
        return {"valores": vals, "total": money(sum((d[c] for c in used), ZERO))}

    return {
        "inicio": start, "fim": end, "colunas": [{**c, "id": str(c["id"])} for c in columns],
        "saldo_inicial": fmt(opening),
        "movimentos": [{"descricao": k, **fmt(v)} for k, v in rows.items() if any(v[c] for c in used)],
        "saldo_final": fmt(closing),
        "confere": all(money(computed[c]) == closing[c] for c in col_ids),
    }


def retained_earnings_statement(db: Session, company_id: int, start: date, end: date) -> dict:
    """DLPA: coluna de lucros ou prejuízos acumulados da DMPL."""
    by_id = _accounts(db, company_id)
    lucros = next((a for a in by_id.values() if a.system_key == "lucros_acumulados"), None)
    if lucros is None:
        raise DomainError("Vincule a função 'lucros_acumulados' a uma conta para gerar a DLPA.", code="conta_sistema_ausente")
    _, cols_list = _pl_columns(by_id)
    col = _column_of(lucros, {c.id: c for c in cols_list}, by_id)
    dmpl = equity_statement(db, company_id, start, end)
    k = str(col)
    if k not in {c["id"] for c in dmpl["colunas"]}:
        return {"inicio": start, "fim": end, "conta": by_id[col].name, "saldo_inicial": ZERO, "movimentos": [], "saldo_final": ZERO,
                "resultado_nao_apurado": dmpl["saldo_final"]["valores"].get("resultado", ZERO)}
    return {
        "inicio": start, "fim": end, "conta": by_id[col].name,
        "saldo_inicial": dmpl["saldo_inicial"]["valores"][k],
        "movimentos": [{"descricao": m["descricao"], "valor": m["valores"][k]} for m in dmpl["movimentos"] if m["valores"][k]],
        "saldo_final": dmpl["saldo_final"]["valores"][k],
        "resultado_nao_apurado": dmpl["saldo_final"]["valores"].get("resultado", ZERO),
    }
