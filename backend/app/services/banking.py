"""Contas bancárias, importação OFX e contabilização de movimentações."""
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Account,
    BankAccount,
    BankTransaction,
    ClassificationRule,
    Company,
    Confidence,
    Direction,
    EntryOrigin,
    EntryStatus,
    JournalEntry,
    JournalLine,
    MatchType,
    OfxImport,
    Reconciliation,
    ReconMethod,
    Settlement,
    TxNature,
    TxStatus,
    User,
)
from app.services.classifier import Classifier, learn, nature_from_account, rule_pattern
from app.services.common import DomainError, audit, only_digits, snapshot
from app.services.ledger import LineInput, create_entry, ensure_open, reverse_entry
from app.services.ofx import BANKS, OfxStatement, normalize_account_number, parse_ofx


def create_bank_account(db: Session, company_id: int, user: User, bank_code: str, agency: str, account_number: str,
                        description: str | None = None, ledger_account_id: int | None = None) -> BankAccount:
    code = only_digits(bank_code).zfill(3)[-3:]
    if not code or not agency or not account_number:
        raise DomainError("Informe banco, agência e conta.")
    bank_name = BANKS.get(code, f"Banco {code}")
    if ledger_account_id:
        acc = db.get(Account, ledger_account_id)
        if not acc or acc.company_id != company_id or not acc.is_analytic:
            raise DomainError("Conta contábil inválida para a conta bancária.")
    else:
        parent = db.scalar(select(Account).where(Account.company_id == company_id, Account.system_key == "bancos"))
        if parent is None or parent.is_analytic:
            raise DomainError("Conta sintética 'Bancos conta movimento' não encontrada. Informe a conta contábil manualmente.")
        n = db.scalar(select(func.count()).select_from(Account).where(Account.parent_id == parent.id)) or 0
        acc = Account(
            company_id=company_id, parent_id=parent.id, code=f"{parent.code}.{n + 1:02d}",
            name=f"{bank_name} ag. {agency} c/c {account_number}", type=parent.type, nature=parent.nature,
            is_analytic=True, level=parent.level + 1, is_active=True,
        )
        db.add(acc)
        db.flush()
    ba = BankAccount(company_id=company_id, bank_code=code, bank_name=bank_name, agency=agency.strip(),
                     account_number=account_number.strip(), description=description, ledger_account_id=acc.id, is_active=True)
    db.add(ba)
    db.flush()
    audit(db, user, "conta_bancaria.criar", "bank_account", ba.id, company_id=company_id, after=snapshot(ba))
    return ba


def match_bank_account(db: Session, company_id: int, st: OfxStatement) -> BankAccount | None:
    if not st.account_id:
        return None
    file_acct = normalize_account_number(st.account_id)
    file_bank = only_digits(st.bank_id or "").zfill(3)[-3:] if st.bank_id else None
    for ba in db.scalars(select(BankAccount).where(BankAccount.company_id == company_id, BankAccount.is_active.is_(True))):
        if file_bank and ba.bank_code != file_bank:
            continue
        mine = normalize_account_number(ba.account_number)
        # Alguns bancos enviam a conta com dígito, outros sem, ou com a agência à frente.
        if file_acct == mine or file_acct.endswith(mine) or mine.endswith(file_acct) or file_acct[:-1] == mine or mine[:-1] == file_acct:
            return ba
    return None


def import_ofx(db: Session, company_id: int, user: User, filename: str, raw: bytes, bank_account_id: int | None = None) -> dict:
    parsed = parse_ofx(raw)
    if len(parsed.statements) > 1 and bank_account_id:
        raise DomainError("O arquivo contém mais de um extrato; importe sem escolher a conta para identificação automática.")
    results = []
    classifier = None
    company = db.get(Company, company_id)
    for st in parsed.statements:
        if bank_account_id:
            ba = db.get(BankAccount, bank_account_id)
            if ba is None or ba.company_id != company_id:
                raise DomainError("Conta bancária não encontrada.", status_code=404)
        else:
            ba = match_bank_account(db, company_id, st)
            if ba is None:
                raise DomainError(
                    "Não encontrei conta bancária cadastrada correspondente ao extrato. Escolha a conta ou cadastre-a.",
                    status_code=409, code="conta_nao_identificada",
                    extra={"banco": st.bank_id, "nome_banco": BANKS.get((st.bank_id or "").zfill(3)[-3:]) or parsed.org,
                           "agencia": st.branch_id, "conta": st.account_id},
                )
        imp = OfxImport(
            company_id=company_id, bank_account_id=ba.id, filename=filename[:255], file_sha256=parsed.sha256,
            org=parsed.org, fid=parsed.fid, file_bank_id=st.bank_id, file_branch_id=st.branch_id, file_account_id=st.account_id,
            currency=st.currency, start_date=st.start_date, end_date=st.end_date, ledger_balance=st.ledger_balance,
            ledger_balance_date=st.ledger_balance_date, total_transactions=len(st.transactions),
            imported_transactions=0, duplicate_transactions=0, imported_by=user.id,
        )
        db.add(imp)
        db.flush()
        existing = set(db.scalars(select(BankTransaction.dedupe_key).where(
            BankTransaction.bank_account_id == ba.id,
            BankTransaction.dedupe_key.in_([t.dedupe_key for t in st.transactions] or [""]))))
        new_txs = []
        for t in st.transactions:
            if t.dedupe_key in existing:
                imp.duplicate_transactions += 1
                continue
            existing.add(t.dedupe_key)
            tx = BankTransaction(
                company_id=company_id, bank_account_id=ba.id, import_id=imp.id, fitid=t.fitid, dedupe_key=t.dedupe_key,
                date=t.date, amount=t.amount, trntype=t.trntype, description=t.description, checknum=t.checknum,
                status=TxStatus.PENDENTE,
            )
            # Possível duplicidade: mesmo dia, valor e descrição já importados por outro arquivo, com FITID diferente.
            dup = db.scalar(select(BankTransaction.id).where(
                BankTransaction.bank_account_id == ba.id, BankTransaction.date == t.date,
                BankTransaction.amount == t.amount, BankTransaction.description == t.description,
                BankTransaction.import_id != imp.id).limit(1))
            tx.possible_duplicate_of_id = dup
            db.add(tx)
            new_txs.append(tx)
            imp.imported_transactions += 1
        db.flush()
        classifier = classifier or Classifier(db, company_id)
        auto_posted = settled = 0
        from app.services import auto_settle
        for tx in new_txs:
            s = classifier.apply(tx)
            if auto_settle.settle_from_statement(db, company_id, user, tx):  # título em aberto com o mesmo valor: baixa
                settled += 1
                continue
            if (company.auto_post_high_confidence and s.level == Confidence.ALTA and s.account_id
                    and tx.possible_duplicate_of_id is None):
                post_transaction(db, company_id, user, tx, s.account_id, s.cost_center_id, None, automatic=True)
                auto_posted += 1
        audit(db, user, "ofx.importar", "ofx_import", imp.id, company_id=company_id, after={
            "arquivo": filename, "conta_bancaria": ba.id, "total": imp.total_transactions,
            "novas": imp.imported_transactions, "duplicadas": imp.duplicate_transactions, "contabilizadas_automaticamente": auto_posted,
            "titulos_baixados": settled})
        results.append({"import": imp, "bank_account": ba, "auto_posted": auto_posted, "settled": settled})
    return {"results": results, "bank_name": parsed.bank_name}


def post_transaction(db: Session, company_id: int, user: User, tx: BankTransaction, account_id: int,
                     cost_center_id: int | None, history: str | None, automatic: bool = False,
                     nature: TxNature | None = None):
    if tx.status != TxStatus.PENDENTE:
        raise DomainError("Esta movimentação já foi tratada (contabilizada, conciliada ou ignorada).", status_code=409)
    ba = db.get(BankAccount, tx.bank_account_id)
    acc = db.get(Account, account_id)
    if acc is None or acc.company_id != company_id:
        raise DomainError("Conta contábil inválida.")
    if acc.id == ba.ledger_account_id:
        raise DomainError("A contrapartida não pode ser a própria conta do banco.")
    amount = abs(tx.amount)
    hist = history or f"{tx.description} ({ba.bank_name})"
    if tx.amount > 0:
        lines = [LineInput(account_id=ba.ledger_account_id, debit=amount),
                 LineInput(account_id=acc.id, credit=amount, cost_center_id=cost_center_id)]
    else:
        lines = [LineInput(account_id=acc.id, debit=amount, cost_center_id=cost_center_id),
                 LineInput(account_id=ba.ledger_account_id, credit=amount)]
    entry = create_entry(db, company_id, user, tx.date, hist, lines, origin=EntryOrigin.BANCO, document=tx.fitid and tx.fitid[:60])
    bank_line = next(l for l in entry.lines if l.account_id == ba.ledger_account_id)
    db.add(Reconciliation(company_id=company_id, bank_transaction_id=tx.id, journal_line_id=bank_line.id,
                          method=ReconMethod.GERADO, created_by=user.id if user else None,
                          note="Contabilizado automaticamente por regra aprovada" if automatic else None))
    tx.status = TxStatus.CONTABILIZADO
    tx.journal_entry_id = entry.id
    final_nature = nature or (tx.suggested_nature if tx.suggested_account_id == acc.id and tx.suggested_nature else nature_from_account(acc))
    if tx.rule_id and tx.suggested_account_id == acc.id:
        rule = db.get(ClassificationRule, tx.rule_id)
        if rule:
            rule.times_applied += 1
    if not automatic:
        learn(db, company_id, tx, acc, cost_center_id, final_nature)
    db.flush()
    return entry


EDIT_REASON = "Correção da classificação da movimentação bancária"


def posting_info(db: Session, tx: BankTransaction) -> dict | None:
    """Lançamento contábil ligado à movimentação (gerado por ela ou conciliado) e a contrapartida usada."""
    entry = db.get(JournalEntry, tx.journal_entry_id) if tx.journal_entry_id else None
    if entry is None:
        rec = db.scalar(select(Reconciliation).where(Reconciliation.bank_transaction_id == tx.id))
        line = db.get(JournalLine, rec.journal_line_id) if rec else None
        entry = db.get(JournalEntry, line.entry_id) if line else None
    if entry is None:
        return None
    ba = db.get(BankAccount, tx.bank_account_id)
    others = [l for l in entry.lines if l.account_id != ba.ledger_account_id]
    counter = others[0] if len(others) == 1 else None
    acc = db.get(Account, counter.account_id) if counter else None
    return {"lancamento_id": entry.id, "numero": entry.number, "origem": entry.origin.value, "historico": entry.history,
            "account_id": acc.id if acc else None, "codigo": acc.code if acc else None, "conta": acc.name if acc else None,
            "centro_custo_id": counter.cost_center_id if counter else None,
            "editavel": entry.origin == EntryOrigin.BANCO and entry.status == EntryStatus.CONTABILIZADO}


def edit_transaction(db: Session, company_id: int, user: User, tx: BankTransaction, account_id: int,
                     cost_center_id: int | None, history: str | None, nature: TxNature | None = None,
                     reason: str | None = None):
    """Altera a classificação de uma movimentação já contabilizada.

    Lançamentos contabilizados não são apagados: o lançamento anterior é estornado (com o motivo) e um novo
    lançamento é gerado com a conta, o centro de custo e o histórico corrigidos. Data e valor continuam os do extrato.
    """
    if tx.status == TxStatus.PENDENTE:
        return post_transaction(db, company_id, user, tx, account_id, cost_center_id, history, nature=nature)
    if tx.status == TxStatus.IGNORADO:
        raise DomainError("A movimentação está desconsiderada; restaure-a antes de classificar.", status_code=409)
    if tx.status == TxStatus.CONCILIADO:
        raise DomainError("Esta movimentação foi conciliada com um lançamento já existente. Desfaça a conciliação "
                          "para classificá-la de outra forma, ou corrija o lançamento original.", status_code=409)
    entry = db.get(JournalEntry, tx.journal_entry_id) if tx.journal_entry_id else None
    if entry is None:
        raise DomainError("Lançamento da movimentação não encontrado.", status_code=404)
    if entry.origin != EntryOrigin.BANCO:
        raise DomainError("Esta movimentação foi baixada por outro módulo (financeiro ou folha). "
                          "Use \"Desfazer\" para estorná-la e depois classifique de novo.", status_code=409)
    ensure_open(db, company_id, tx.date)
    old = posting_info(db, tx)
    motive = (reason or "").strip() or EDIT_REASON
    reverse_entry(db, company_id, entry.id, user, motive, reversal_date=entry.date)
    db.refresh(tx)
    new = post_transaction(db, company_id, user, tx, account_id, cost_center_id, history, nature=nature)
    audit(db, user, "movimentacao.editar", "bank_transaction", tx.id, company_id=company_id,
          before={"lancamento": old["numero"], "conta": old["codigo"], "centro_custo_id": old["centro_custo_id"], "historico": old["historico"]},
          after={"lancamento": new.number, "conta_id": account_id, "centro_custo_id": cost_center_id, "historico": new.history, "motivo": motive})
    return new


def undo_transaction(db: Session, company_id: int, user: User, tx: BankTransaction, reason: str) -> JournalEntry:
    """Estorna o lançamento gerado pela movimentação; ela volta a ficar pendente."""
    if tx.status != TxStatus.CONTABILIZADO or not tx.journal_entry_id:
        raise DomainError("Só movimentações contabilizadas podem ser desfeitas por aqui.", status_code=409)
    rev = reverse_entry(db, company_id, tx.journal_entry_id, user, reason)
    db.refresh(tx)
    return rev


def create_rule_from_tx(db: Session, company_id: int, user: User, tx: BankTransaction, account_id: int,
                        cost_center_id: int | None, auto_approve: bool, pattern: str | None = None) -> ClassificationRule:
    acc = db.get(Account, account_id)
    pat = (pattern or rule_pattern(tx.description)).strip()
    if len(pat) < 3:
        raise DomainError("Padrão da regra muito curto; informe um texto de pelo menos 3 caracteres.")
    rule = ClassificationRule(
        company_id=company_id, name=f"{pat[:60]} → {acc.code}", match_type=MatchType.CONTEM, pattern=pat,
        direction=Direction.ENTRADA if tx.amount > 0 else Direction.SAIDA, account_id=account_id,
        cost_center_id=cost_center_id, nature=nature_from_account(acc), auto_approve=auto_approve, priority=100,
        is_active=True, created_by=user.id,
    )
    db.add(rule)
    db.flush()
    audit(db, user, "regra.criar", "classification_rule", rule.id, company_id=company_id, after=snapshot(rule))
    return rule


def reclassify_pending(db: Session, company_id: int, bank_account_id: int | None = None) -> int:
    c = Classifier(db, company_id)
    q = select(BankTransaction).where(BankTransaction.company_id == company_id, BankTransaction.status == TxStatus.PENDENTE)
    if bank_account_id:
        q = q.where(BankTransaction.bank_account_id == bank_account_id)
    n = 0
    for tx in db.scalars(q):
        c.apply(tx)
        n += 1
    return n


def candidate_window():
    return timedelta(days=3)


# ------------------------------------------------------------------ exclusão das movimentações do extrato

PURGE_CONFIRMATION = "EXCLUIR"


def _purge_scope(db: Session, company_id: int, bank_account_id: int | None) -> list[BankTransaction]:
    stmt = select(BankTransaction).where(BankTransaction.company_id == company_id)
    if bank_account_id:
        ba = db.get(BankAccount, bank_account_id)
        if ba is None or ba.company_id != company_id:
            raise DomainError("Conta bancária não encontrada.", status_code=404)
        stmt = stmt.where(BankTransaction.bank_account_id == bank_account_id)
    return list(db.scalars(stmt.order_by(BankTransaction.id)))


def _generated_entry(db: Session, tx: BankTransaction) -> JournalEntry | None:
    """Lançamento criado a partir da movimentação (classificação, baixa de título ou pagamento da folha)."""
    if tx.status != TxStatus.CONTABILIZADO or not tx.journal_entry_id:
        return None
    e = db.get(JournalEntry, tx.journal_entry_id)
    return e if e is not None and e.status == EntryStatus.CONTABILIZADO else None


def purge_preview(db: Session, company_id: int, bank_account_id: int | None) -> dict:
    txs = _purge_scope(db, company_id, bank_account_id)
    banco = outros = conciliadas = 0
    for tx in txs:
        e = _generated_entry(db, tx)
        if e is not None:
            if e.origin == EntryOrigin.BANCO:
                banco += 1
            else:
                outros += 1
        elif tx.status == TxStatus.CONCILIADO:
            conciliadas += 1
    imports = db.scalar(select(func.count()).select_from(OfxImport).where(
        OfxImport.company_id == company_id, *([OfxImport.bank_account_id == bank_account_id] if bank_account_id else [])))
    return {"movimentacoes": len(txs), "importacoes": imports or 0,
            "pendentes": sum(1 for t in txs if t.status == TxStatus.PENDENTE),
            "ignoradas": sum(1 for t in txs if t.status == TxStatus.IGNORADO),
            "possiveis_duplicadas": sum(1 for t in txs if t.possible_duplicate_of_id),
            "lancamentos_do_extrato": banco, "baixas_e_pagamentos": outros, "conciliadas": conciliadas,
            "confirmacao": PURGE_CONFIRMATION}


def purge_statements(db: Session, company_id: int, user: User, bank_account_id: int | None, reason: str,
                     confirmation: str, include_settlements: bool = False) -> dict:
    """Exclui as movimentações importadas dos extratos (e os registros das importações OFX).

    Nada é apagado da contabilidade: os lançamentos gerados pela classificação das movimentações são estornados
    (com o motivo). Baixas de títulos e pagamentos da folha feitos a partir do extrato continuam valendo, só deixam
    de apontar para a movimentação, a menos que se peça para estorná-los também. Conciliações com lançamentos que já
    existiam são desfeitas (o lançamento fica). As regras de classificação e o aprendizado são mantidos.
    """
    if (confirmation or "").strip().upper() != PURGE_CONFIRMATION:
        raise DomainError(f'Para confirmar, digite {PURGE_CONFIRMATION}.')
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise DomainError("Informe o motivo da exclusão.")
    txs = _purge_scope(db, company_id, bank_account_id)
    if not txs:
        raise DomainError("Não há movimentações de extrato para excluir.", status_code=409)
    motive = f"Exclusão das movimentações do extrato: {reason}"
    reversed_ids: set[int] = set()
    estornados = mantidos = 0
    for tx in txs:
        e = _generated_entry(db, tx)
        if e is None or e.id in reversed_ids:
            continue
        if e.origin == EntryOrigin.BANCO or include_settlements:
            reverse_entry(db, company_id, e.id, user, motive)
            reversed_ids.add(e.id)
            estornados += 1
        else:
            mantidos += 1
    ids = [t.id for t in txs]
    conciliacoes = 0
    for rec in db.scalars(select(Reconciliation).where(Reconciliation.bank_transaction_id.in_(ids))):
        db.delete(rec)
        conciliacoes += 1
    for s in db.scalars(select(Settlement).where(Settlement.bank_transaction_id.in_(ids))):
        s.bank_transaction_id = None
    db.flush()
    db.execute(BankTransaction.__table__.update().where(BankTransaction.id.in_(ids)).values(possible_duplicate_of_id=None))
    db.execute(BankTransaction.__table__.update().where(BankTransaction.possible_duplicate_of_id.in_(ids))
               .values(possible_duplicate_of_id=None))
    db.execute(BankTransaction.__table__.delete().where(BankTransaction.id.in_(ids)))
    imp_stmt = OfxImport.__table__.delete().where(OfxImport.company_id == company_id)
    if bank_account_id:
        imp_stmt = imp_stmt.where(OfxImport.bank_account_id == bank_account_id)
    importacoes = db.execute(imp_stmt).rowcount
    db.expire_all()
    res = {"movimentacoes": len(ids), "importacoes": importacoes, "lancamentos_estornados": estornados,
           "baixas_mantidas": mantidos, "conciliacoes_desfeitas": conciliacoes}
    audit(db, user, "extrato.excluir_movimentacoes", "company", company_id, company_id=company_id,
          after={**res, "conta_bancaria": bank_account_id or "todas", "estornar_baixas": include_settlements, "motivo": reason})
    db.flush()
    return res
