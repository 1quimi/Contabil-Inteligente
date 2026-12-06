"""Motor de classificação de movimentações bancárias.

Ordem de decisão:
1. Regras aprovadas pelo usuário (auto_approve => ALTA confiança, contabilização automática).
2. Aprendizado: classificações aprovadas anteriormente para descrições equivalentes.
3. Detecção da natureza (transferência própria, aplicação, empréstimo, aporte, estorno, tributos).
4. Conhecimento de mercado (concessionárias, tarifas, telecom etc.).

Nunca marca transferências, empréstimos, aportes, aplicações ou estornos como receita/despesa.
Somente regras previamente aprovadas geram ALTA confiança.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Account,
    AccountType,
    BankAccount,
    BankTransaction,
    ClassificationRule,
    Company,
    Confidence,
    Direction,
    LearnedPattern,
    MatchType,
    TxNature,
)
from app.services.common import only_digits

HIGH, MEDIUM = Decimal("0.90"), Decimal("0.60")

STOP = {"DE", "DA", "DO", "DOS", "DAS", "E", "EM", "PARA", "P", "S", "A", "O", "LTDA", "ME", "EPP", "SA", "EIRELI"}


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def normalize(text: str) -> str:
    t = strip_accents(text or "").upper()
    t = re.sub(r"[^A-Z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def pattern_key(text: str) -> str:
    """Chave de aprendizado: descrição sem números, datas e palavras irrelevantes."""
    tokens = [w for w in normalize(text).split() if not any(ch.isdigit() for ch in w) and w not in STOP and len(w) > 1]
    return " ".join(tokens[:6])


def rule_pattern(text: str) -> str:
    """Padrão sugerido para regra: descrição normalizada sem trechos com números (datas, valores, ids)."""
    return " ".join(w for w in normalize(text).split() if not any(ch.isdigit() for ch in w))


def level_for(conf: Decimal) -> Confidence:
    if conf >= HIGH:
        return Confidence.ALTA
    if conf >= MEDIUM:
        return Confidence.MEDIA
    return Confidence.BAIXA


@dataclass
class Suggestion:
    account_id: int | None
    cost_center_id: int | None
    nature: TxNature | None
    confidence: Decimal
    reason: str
    rule_id: int | None = None

    @property
    def level(self) -> Confidence:
        return level_for(self.confidence)


# (regex, direção, natureza, (chave preferencial, chave alternativa), confiança, motivo)
# A chave preferencial (passivo) é usada quando há saldo provisionado suficiente; senão, a alternativa.
KNOWLEDGE: list[tuple[str, Direction, TxNature, tuple, str, str]] = [
    (r"\bESTORNO\b|\bDEVOLUCAO\b|\bDEVOL\b|CHARGEBACK|\bCANCELAMENTO\b", Direction.AMBOS, TxNature.ESTORNO, (None,), "0.20",
     "Estorno ou devolução: localize o lançamento original e trate como estorno, não como receita ou despesa."),
    (r"MESMA TITULARIDADE|ENTRE CONTAS|TRANSF\w* (PARA|DE) CONTA PROPRIA|CONTA PROPRIA", Direction.AMBOS,
     TxNature.TRANSFERENCIA_INTERNA, ("numerario_transito",), "0.75", "Transferência entre contas próprias (movimentação interna)."),
    (r"\bRENDIMENTO|\bREND\b.*APLIC|\bREMUNERACAO\b.*(APLIC|INVEST)", Direction.ENTRADA, TxNature.RECEITA,
     ("rendimentos_aplicacoes",), "0.75", "Rendimento de aplicação financeira."),
    (r"\bAPLIC\w*|\bRESGATE\b|\bRESG\b|\bCDB\b|\bRDB\b|\bLCI\b|\bLCA\b|INVEST FACIL|POUPANCA|\bFUNDO\b|AUTOMATIC\w* INVEST",
     Direction.AMBOS, TxNature.APLICACAO, ("aplicacoes",), "0.70", "Aplicação ou resgate financeiro (movimentação patrimonial)."),
    (r"EMPRESTIMO|FINANCIAMENTO|CAPITAL DE GIRO|CREDITO PESSOAL|\bCDC\b|PRONAMPE|PRONAMP|\bBNDES\b", Direction.ENTRADA,
     TxNature.EMPRESTIMO, ("emprestimos_cp",), "0.65", "Liberação de empréstimo ou financiamento (passivo, não é receita)."),
    (r"EMPRESTIMO|FINANCIAMENTO|CAPITAL DE GIRO|PARC\w* (EMPREST|FINANC)|PRONAMPE|\bBNDES\b", Direction.SAIDA,
     TxNature.EMPRESTIMO, ("emprestimos_cp",), "0.45",
     "Parcela de empréstimo: separe amortização (passivo) de juros (despesa financeira) antes de aprovar."),
    (r"\bAPORTE\b|INTEGRALIZ|AUMENTO DE CAPITAL|\bAFAC\b", Direction.ENTRADA, TxNature.APORTE, ("capital_social",), "0.60",
     "Aporte de sócio (patrimônio líquido, não é receita). Confirme se é capital ou AFAC."),
    (r"\bFGTS\b|\bGRF\b|FGTS DIGITAL", Direction.SAIDA, TxNature.TRIBUTO, ("fgts_recolher", "despesa_fgts"), "0.75", "Recolhimento de FGTS."),
    (r"\bGPS\b|\bINSS\b|PREVIDENCIA SOCIAL", Direction.SAIDA, TxNature.TRIBUTO, ("inss_recolher", "despesa_inss"), "0.70", "Recolhimento de INSS."),
    (r"\bDAS\b|SIMPLES NAC|\bDASN\b|\bPGDAS", Direction.SAIDA, TxNature.TRIBUTO, ("simples_recolher", "deducao_simples"), "0.75",
     "Recolhimento do Simples Nacional (DAS)."),
    (r"\bICMS\b|\bGARE\b|\bDARE\b|\bDAE\b", Direction.SAIDA, TxNature.TRIBUTO, ("icms_recolher", "tributos_recolher"), "0.60", "Recolhimento de ICMS ou tributo estadual."),
    (r"\bISS\b|\bISSQN\b", Direction.SAIDA, TxNature.TRIBUTO, ("iss_recolher", "tributos_recolher"), "0.65", "Recolhimento de ISS."),
    (r"\bIPTU\b", Direction.SAIDA, TxNature.DESPESA, ("despesa_iptu",), "0.75", "IPTU."),
    (r"\bIOF\b", Direction.SAIDA, TxNature.DESPESA, ("despesa_iof",), "0.85", "IOF cobrado pelo banco."),
    (r"\bDARF\b|RECEITA FEDERAL|\bIRPJ\b|\bCSLL\b|\bPIS\b|\bCOFINS\b", Direction.SAIDA, TxNature.TRIBUTO,
     ("tributos_recolher",), "0.50", "Tributo federal (DARF): identifique o código de receita para a conta correta."),
    (r"PRO ?LABORE", Direction.SAIDA, TxNature.DESPESA, ("pro_labore_pagar", "despesa_pro_labore"), "0.75", "Pagamento de pró-labore."),
    (r"SALARIO|\bFOLHA\b|PAGTO FUNC|PAG FUNC|PROVENTOS|\bFERIAS\b|RESCISAO", Direction.SAIDA, TxNature.DESPESA,
     ("salarios_pagar", "despesa_salarios"), "0.75", "Pagamento de salários (despesas com pessoal)."),
    (r"TARIFA|\bTAR\b|PACOTE (DE )?SERV|CESTA (DE )?SERV|MANUT\w* (DE )?CONTA|ANUIDADE|\bTX\b.*(TED|DOC|PIX)|CUSTAS? (TED|DOC)",
     Direction.SAIDA, TxNature.DESPESA, ("despesa_tarifas",), "0.85", "Tarifa bancária (despesa financeira)."),
    (r"JUROS|ENCARGOS|\bMORA\b", Direction.SAIDA, TxNature.DESPESA, ("despesa_juros",), "0.70", "Juros ou encargos (despesa financeira)."),
    (r"\bMULTA\b", Direction.SAIDA, TxNature.DESPESA, ("despesa_multas",), "0.60", "Multa por atraso."),
    (r"ENERGIA|ELETRIC|ELETROPAULO|\bCEMIG\b|\bENEL\b|\bLIGHT\b|\bCOPEL\b|\bCELESC\b|\bCPFL\b|EQUATORIAL|NEOENERGIA|COELBA|CELPE|COSERN|ENERGISA|\bEDP\b|ELEKTRO|\bRGE\b|\bCEEE\b",
     Direction.SAIDA, TxNature.DESPESA, ("despesa_energia",), "0.80", "Conta de energia elétrica."),
    (r"\bAGUA\b|SANEAMENTO|SABESP|CEDAE|COPASA|SANEPAR|EMBASA|CAGECE|COMPESA|CORSAN|CASAN|CAESB|SANEAGO|CAERN|CAGEPA|COSANPA|\bSAAE\b|AGUAS DE",
     Direction.SAIDA, TxNature.DESPESA, ("despesa_agua",), "0.80", "Conta de água e esgoto."),
    (r"\bVIVO\b|\bCLARO\b|\bTIM\b|\bOI\b|TELEFONICA|INTERNET|TELECOM|EMBRATEL|ALGAR|BRISANET|\bNET\b|\bFIBRA\b",
     Direction.SAIDA, TxNature.DESPESA, ("despesa_telecom",), "0.75", "Telefone ou internet (telecomunicações)."),
    (r"ALUGUEL|ALUGUER|LOCACAO (DE )?IMOVEL|IMOBILIARIA", Direction.SAIDA, TxNature.DESPESA, ("alugueis_pagar", "despesa_aluguel"), "0.75",
     "Aluguel (despesa com ocupação)."),
    (r"CONDOMINIO", Direction.SAIDA, TxNature.DESPESA, ("despesa_condominio",), "0.75", "Condomínio."),
    (r"HONORARIO|CONTABILIDADE|ESCRITORIO CONTABIL", Direction.SAIDA, TxNature.DESPESA, ("despesa_honorarios_contabeis",), "0.65", "Honorários contábeis."),
    (r"SEGURO|SEGURADORA", Direction.SAIDA, TxNature.DESPESA, ("despesa_seguros",), "0.65", "Seguros."),
    (r"\bPOSTO\b|COMBUST|SHELL|IPIRANGA", Direction.SAIDA, TxNature.DESPESA, ("despesa_combustivel",), "0.60", "Combustível."),
    (r"GOOGLE|MICROSOFT|AMAZON WEB|\bAWS\b|ADOBE|DROPBOX|\bZOOM\b", Direction.SAIDA, TxNature.DESPESA, ("despesa_software",), "0.60",
     "Software ou assinatura."),
    (r"CIELO|\bREDE\b|\bSTONE\b|GETNET|PAGSEGURO|SUMUP|MERCADO ?PAGO|SAFRAPAY|\bVERO\b", Direction.ENTRADA, TxNature.RECEITA,
     ("clientes",), "0.60", "Recebimento de adquirente de cartão (vendas). Confirme se as vendas já foram contabilizadas em Clientes."),
    (r"\bPIX\b|\bTED\b|\bDOC\b|TRANSF|DEPOSITO|\bDEP\b|BOLETO|LIQUIDACAO|COBRANCA|\bCRED", Direction.ENTRADA, TxNature.RECEITA,
     ("receita_servicos",), "0.40",
     "Possível recebimento de cliente. Confirme se é receita, adiantamento, empréstimo, aporte ou transferência própria."),
    (r"\bPIX\b|\bTED\b|\bDOC\b|TRANSF|BOLETO|PAGAMENTO|PAGTO|\bPAG\b|DEBITO|COMPRA", Direction.SAIDA, TxNature.DESPESA,
     (None,), "0.30", "Possível pagamento a fornecedor. Identifique o fornecedor e a natureza do gasto."),
]
_COMPILED = [(re.compile(r), d, n, k, Decimal(c), why) for r, d, n, k, c, why in KNOWLEDGE]


def direction_of(amount: Decimal) -> Direction:
    return Direction.ENTRADA if amount > 0 else Direction.SAIDA


def rule_matches(rule: ClassificationRule, tx: BankTransaction) -> bool:
    if rule.direction != Direction.AMBOS and rule.direction != direction_of(tx.amount):
        return False
    absval = abs(tx.amount)
    if rule.min_amount is not None and absval < rule.min_amount:
        return False
    if rule.max_amount is not None and absval > rule.max_amount:
        return False
    desc, pat = normalize(tx.description), normalize(rule.pattern)
    if rule.match_type == MatchType.CONTEM:
        return pat in desc
    if rule.match_type == MatchType.COMECA_COM:
        return desc.startswith(pat)
    if rule.match_type == MatchType.IGUAL:
        return desc == pat
    try:
        return re.search(rule.pattern, strip_accents(tx.description).upper()) is not None
    except re.error:
        return False


def nature_from_account(acc: Account) -> TxNature:
    if acc.type == AccountType.RECEITA:
        return TxNature.RECEITA
    if acc.type == AccountType.DESPESA:
        return TxNature.DESPESA
    return TxNature.PATRIMONIAL


class Classifier:
    def __init__(self, db: Session, company_id: int):
        self.db = db
        self.company = db.get(Company, company_id)
        self.company_id = company_id
        self.rules = list(db.scalars(
            select(ClassificationRule)
            .where(ClassificationRule.company_id == company_id, ClassificationRule.is_active.is_(True))
            .order_by(ClassificationRule.priority, ClassificationRule.id)
        ))
        self.keys = {a.system_key: a for a in db.scalars(
            select(Account).where(Account.company_id == company_id, Account.system_key.is_not(None),
                                  Account.is_analytic.is_(True), Account.is_active.is_(True))
        )}
        self.own_accounts = list(db.scalars(select(BankAccount).where(BankAccount.company_id == company_id)))
        name_tokens = [w for w in normalize(self.company.razao_social).split() if len(w) > 3 and w not in STOP]
        self.own_name = " ".join(name_tokens[:3]) if len(name_tokens) >= 2 else None
        self._balances: dict[int, Decimal] = {}

    def _credit_balance(self, account: Account, until) -> Decimal:
        from app.services.ledger import account_balance
        if account.id not in self._balances:
            self._balances[account.id] = -account_balance(self.db, self.company_id, account.id, until)
        return self._balances[account.id]

    def _by_rules(self, tx) -> Suggestion | None:
        for r in self.rules:
            if rule_matches(r, tx):
                conf = Decimal("0.99") if r.auto_approve else Decimal("0.85")
                kind = "aprovada para contabilização automática" if r.auto_approve else "sugestão (exige aprovação)"
                return Suggestion(r.account_id, r.cost_center_id, r.nature, conf, f"Regra '{r.name}' {kind}.", r.id)
        return None

    def _by_learning(self, tx) -> Suggestion | None:
        key = pattern_key(tx.description)
        if not key:
            return None
        rows = list(self.db.scalars(select(LearnedPattern).where(
            LearnedPattern.company_id == self.company_id, LearnedPattern.key == key,
            LearnedPattern.direction == direction_of(tx.amount))))
        if not rows:
            return None
        total = sum(r.count for r in rows)
        best = max(rows, key=lambda r: r.count)
        share = Decimal(best.count) / Decimal(total)
        conf = (share * min(Decimal("0.88"), Decimal("0.55") + Decimal("0.10") * best.count)).quantize(Decimal("0.001"))
        acc = self.db.get(Account, best.account_id)
        if acc is None or not acc.is_active:
            return None
        return Suggestion(best.account_id, best.cost_center_id, best.nature, conf,
                          f"Aprendido: {best.count} de {total} classificação(ões) anterior(es) de '{key}' foram para {acc.code} - {acc.name}.")

    def _internal_transfer(self, tx) -> Suggestion | None:
        desc = normalize(tx.description)
        cnpj = only_digits(self.company.cnpj)
        hit = None
        if cnpj and cnpj in only_digits(tx.description):
            hit = "a descrição contém o CNPJ da própria empresa"
        elif self.own_name and self.own_name in desc:
            hit = "a descrição contém o nome da própria empresa"
        else:
            other_ids = [b.id for b in self.own_accounts if b.id != tx.bank_account_id]
            if other_ids:
                mirror = self.db.scalar(select(BankTransaction.id).where(
                    BankTransaction.bank_account_id.in_(other_ids),
                    BankTransaction.amount == -tx.amount,
                    BankTransaction.date.between(tx.date - timedelta(days=1), tx.date + timedelta(days=1)),
                ).limit(1))
                if mirror:
                    hit = "há movimentação de mesmo valor e sentido oposto em outra conta da empresa"
        if not hit:
            return None
        acc = self.keys.get("numerario_transito")
        return Suggestion(acc.id if acc else None, None, TxNature.TRANSFERENCIA_INTERNA, Decimal("0.80"),
                          f"Provável transferência entre contas próprias: {hit}. Não gera receita nem despesa.")

    def _by_knowledge(self, tx) -> Suggestion | None:
        desc = strip_accents(tx.description).upper()
        desc = re.sub(r"[^A-Z0-9 ]+", " ", desc)
        d = direction_of(tx.amount)
        for rx, direction, nature, keys, conf, why in _COMPILED:
            if direction != Direction.AMBOS and direction != d:
                continue
            if not rx.search(desc):
                continue
            account = None
            primary = self.keys.get(keys[0]) if keys[0] else None
            if len(keys) > 1:
                alt = self.keys.get(keys[1])
                # Liquida o passivo provisionado se houver saldo suficiente; senão, reconhece a despesa.
                if primary is not None and self._credit_balance(primary, tx.date) >= abs(tx.amount):
                    account = primary
                    why += f" Liquida obrigação provisionada em {primary.code}."
                else:
                    account = alt or primary
            else:
                account = primary
            if account is None and keys[0] is not None:
                conf = min(conf, Decimal("0.30"))
                why += " Conta correspondente não encontrada no plano de contas."
            return Suggestion(account.id if account else None, None, nature, conf, why)
        return None

    def suggest(self, tx: BankTransaction) -> Suggestion:
        rule = self._by_rules(tx)
        if rule:
            return rule
        candidates = [s for s in (self._by_learning(tx), self._internal_transfer(tx), self._by_knowledge(tx)) if s]
        # Natureza específica (transferência, estorno etc.) prevalece sobre aprendizado fraco.
        if candidates:
            best = max(candidates, key=lambda s: s.confidence)
            return best
        return Suggestion(None, None, None, Decimal("0.00"), "Nenhum padrão reconhecido. Classifique manualmente.")

    def apply(self, tx: BankTransaction) -> Suggestion:
        s = self.suggest(tx)
        tx.suggested_account_id = s.account_id
        tx.suggested_cost_center_id = s.cost_center_id
        tx.suggested_nature = s.nature
        tx.confidence = s.confidence
        tx.confidence_level = s.level if s.account_id else Confidence.BAIXA
        tx.classification_reason = s.reason
        tx.rule_id = s.rule_id
        return s


def learn(db: Session, company_id: int, tx: BankTransaction, account: Account, cost_center_id: int | None, nature: TxNature) -> None:
    key = pattern_key(tx.description)
    if not key:
        return
    d = direction_of(tx.amount)
    row = db.scalar(select(LearnedPattern).where(
        LearnedPattern.company_id == company_id, LearnedPattern.key == key,
        LearnedPattern.direction == d, LearnedPattern.account_id == account.id))
    if row is None:
        row = LearnedPattern(company_id=company_id, key=key, direction=d, account_id=account.id,
                             cost_center_id=cost_center_id, nature=nature, count=0)
        db.add(row)
    row.count += 1
    row.cost_center_id = cost_center_id
    row.nature = nature
    from sqlalchemy import func
    row.last_used_at = func.now()
