"""Leitor de arquivos OFX 1.x (SGML) e 2.x (XML), tolerante às variações dos bancos brasileiros."""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from app.services.common import DomainError, only_digits

# Códigos de compensação (COMPE) dos principais bancos.
BANKS = {
    "001": "Banco do Brasil",
    "003": "Banco da Amazônia",
    "004": "Banco do Nordeste",
    "021": "Banestes",
    "033": "Santander",
    "037": "Banpará",
    "041": "Banrisul",
    "047": "Banese",
    "070": "BRB",
    "077": "Banco Inter",
    "085": "Ailos",
    "104": "Caixa Econômica Federal",
    "133": "Cresol",
    "136": "Unicred",
    "208": "BTG Pactual",
    "212": "Banco Original",
    "237": "Bradesco",
    "260": "Nubank",
    "290": "PagBank",
    "323": "Mercado Pago",
    "336": "C6 Bank",
    "341": "Itaú Unibanco",
    "380": "PicPay",
    "389": "Mercantil do Brasil",
    "422": "Safra",
    "633": "Rendimento",
    "655": "Votorantim",
    "707": "Daycoval",
    "741": "Ribeirão Preto",
    "745": "Citibank",
    "748": "Sicredi",
    "756": "Sicoob",
}


@dataclass
class OfxTransaction:
    fitid: str | None
    trntype: str | None
    date: date
    amount: Decimal
    description: str
    checknum: str | None
    dedupe_key: str = ""


@dataclass
class OfxStatement:
    bank_id: str | None
    branch_id: str | None
    account_id: str | None
    account_type: str | None
    currency: str | None
    start_date: date | None
    end_date: date | None
    ledger_balance: Decimal | None
    ledger_balance_date: date | None
    transactions: list[OfxTransaction] = field(default_factory=list)


@dataclass
class OfxFile:
    org: str | None
    fid: str | None
    statements: list[OfxStatement]
    sha256: str

    @property
    def bank_name(self) -> str | None:
        st = self.statements[0] if self.statements else None
        code = (st.bank_id or "").zfill(3)[-3:] if st and st.bank_id else None
        return BANKS.get(code) if code else self.org


def _decode(raw: bytes) -> str:
    head = raw[:600].decode("ascii", errors="ignore").upper()
    m = re.search(r'ENCODING="?([A-Z0-9-]+)', head)
    if m and m.group(1) in ("UTF-8", "UTF8"):
        return raw.decode("utf-8", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


TOKEN = re.compile(r"<(/?)([A-Za-z0-9.]+)[^>]*>([^<]*)")


class _Node:
    __slots__ = ("tag", "children", "value")

    def __init__(self, tag):
        self.tag = tag
        self.children: list[_Node] = []
        self.value: str | None = None

    def find(self, tag):
        for c in self.children:
            if c.tag == tag:
                return c
        return None

    def findall(self, tag):
        out = []
        for c in self.children:
            if c.tag == tag:
                out.append(c)
            out.extend(c.findall(tag))
        return out

    def text(self, tag):
        n = self.find(tag)
        return n.value.strip() if n is not None and n.value is not None else None


def _parse_tree(body: str) -> _Node:
    root = _Node("ROOT")
    stack = [root]
    tokens = TOKEN.findall(body)
    # Em OFX 1.x (SGML) elementos folha não têm tag de fechamento; só agregados têm.
    closable = {t.upper() for c, t, _ in tokens if c}
    for closing, tag, text in tokens:
        tag = tag.upper()
        if closing:
            # Fecha agregado (ignora fechamento de elemento folha em OFX 2.x)
            for i in range(len(stack) - 1, 0, -1):
                if stack[i].tag == tag:
                    del stack[i:]
                    break
            continue
        node = _Node(tag)
        stack[-1].children.append(node)
        if text.strip():
            node.value = text.strip()
        elif tag in closable:
            stack.append(node)
        else:
            node.value = ""
    return root


def parse_ofx_date(value: str | None) -> date | None:
    if not value:
        return None
    m = re.match(r"(\d{4})(\d{2})(\d{2})", value.strip())
    if not m:
        raise DomainError(f"Data inválida no OFX: {value}")
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def parse_amount(value: str | None) -> Decimal | None:
    if value is None:
        return None
    v = value.strip().replace(" ", "").replace("+", "")
    if "," in v and "." in v:
        if v.rfind(",") > v.rfind("."):
            v = v.replace(".", "").replace(",", ".")
        else:
            v = v.replace(",", "")
    elif "," in v:
        v = v.replace(",", ".")
    try:
        return Decimal(v).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise DomainError(f"Valor inválido no OFX: {value}")


def _clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("&amp;", "&")).strip()


def parse_ofx(raw: bytes) -> OfxFile:
    if not raw or b"<OFX" not in raw.upper():
        raise DomainError("O arquivo enviado não é um OFX válido (tag <OFX> não encontrada).", code="ofx_invalido")
    text = _decode(raw)
    body = text[text.upper().find("<OFX"):]
    tree = _parse_tree(body)
    fi = next(iter(tree.findall("FI")), None)
    org = fi.text("ORG") if fi else None
    fid = fi.text("FID") if fi else None

    statements = []
    for st in tree.findall("STMTRS") + tree.findall("CCSTMTRS"):
        acct = st.find("BANKACCTFROM") or st.find("CCACCTFROM")
        tranlist = st.find("BANKTRANLIST")
        ledger = st.find("LEDGERBAL")
        stmt = OfxStatement(
            bank_id=acct.text("BANKID") if acct else None,
            branch_id=acct.text("BRANCHID") if acct else None,
            account_id=acct.text("ACCTID") if acct else None,
            account_type=acct.text("ACCTTYPE") if acct else ("CREDITCARD" if st.tag == "CCSTMTRS" else None),
            currency=st.text("CURDEF"),
            start_date=parse_ofx_date(tranlist.text("DTSTART")) if tranlist else None,
            end_date=parse_ofx_date(tranlist.text("DTEND")) if tranlist else None,
            ledger_balance=parse_amount(ledger.text("BALAMT")) if ledger else None,
            ledger_balance_date=parse_ofx_date(ledger.text("DTASOF")) if ledger else None,
        )
        seen: dict[str, int] = {}
        for t in (tranlist.findall("STMTTRN") if tranlist else []):
            amount = parse_amount(t.text("TRNAMT"))
            d = parse_ofx_date(t.text("DTPOSTED"))
            if amount is None or d is None:
                raise DomainError("Transação sem data ou valor no arquivo OFX.", code="ofx_invalido")
            name, memo = _clean(t.text("NAME")), _clean(t.text("MEMO"))
            desc = memo if not name else (name if not memo or memo == name else f"{name} - {memo}")
            fitid = t.text("FITID")
            tx = OfxTransaction(
                fitid=fitid, trntype=(t.text("TRNTYPE") or "").upper() or None, date=d, amount=amount,
                description=desc or "(sem descrição)", checknum=t.text("CHECKNUM"),
            )
            # Chave de duplicidade: FITID + data + valor (alguns bancos reaproveitam FITID).
            # Sem FITID, usa data/valor/descrição/documento e a ordem de ocorrência no arquivo.
            if fitid:
                base = f"F|{fitid}|{d.isoformat()}|{amount}"
            else:
                base = f"N|{d.isoformat()}|{amount}|{desc.upper()}|{tx.checknum or ''}"
            seen[base] = seen.get(base, 0) + 1
            tx.dedupe_key = hashlib.sha256(f"{base}|{seen[base]}".encode()).hexdigest()
            stmt.transactions.append(tx)
        statements.append(stmt)
    if not statements:
        raise DomainError("Nenhum extrato (STMTRS) encontrado no arquivo OFX.", code="ofx_invalido")
    return OfxFile(org=org, fid=fid, statements=statements, sha256=hashlib.sha256(raw).hexdigest())


def normalize_account_number(v: str | None) -> str:
    return only_digits(v).lstrip("0")
