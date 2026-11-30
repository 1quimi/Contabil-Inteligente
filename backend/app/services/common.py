import re
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from enum import Enum

from sqlalchemy.orm import Session

from app.models import AuditLog, User

CENT = Decimal("0.01")


class DomainError(Exception):
    """Erro de regra de negócio, retornado ao usuário com mensagem em português."""

    def __init__(self, message: str, status_code: int = 422, code: str = "regra_violada", extra: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.extra = extra or {}


def money(value) -> Decimal:
    if value is None:
        return Decimal("0.00")
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_EVEN)


def only_digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def valid_cnpj(cnpj: str) -> bool:
    c = only_digits(cnpj)
    if len(c) != 14 or c == c[0] * 14:
        return False

    def dv(base: str, weights: list[int]) -> str:
        s = sum(int(d) * w for d, w in zip(base, weights))
        r = s % 11
        return "0" if r < 2 else str(11 - r)

    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6] + w1
    d1 = dv(c[:12], w1)
    d2 = dv(c[:12] + d1, w2)
    return c[12:] == d1 + d2


def valid_cpf(cpf: str) -> bool:
    c = only_digits(cpf)
    if len(c) != 11 or c == c[0] * 11:
        return False
    for i in (9, 10):
        s = sum(int(c[j]) * ((i + 1) - j) for j in range(i))
        d = (s * 10) % 11
        if d == 10:
            d = 0
        if d != int(c[i]):
            return False
    return True


def _jsonable(v):
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, Enum):
        return v.value
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


SENSITIVE_FIELDS = {"password", "password_hash", "senha", "responsavel_cpf", "contador_cpf", "token", "pfx", "private_key"}


def snapshot(obj, fields: list[str] | None = None) -> dict:
    """Retrato de um objeto ORM para auditoria, sem campos sensíveis."""
    cols = fields or [c.key for c in obj.__table__.columns]
    out = {}
    for k in cols:
        if k in SENSITIVE_FIELDS:
            out[k] = "***" if getattr(obj, k, None) else None
        else:
            out[k] = _jsonable(getattr(obj, k, None))
    return out


def audit(
    db: Session,
    user: User | None,
    action: str,
    entity: str,
    entity_id=None,
    *,
    company_id: int | None = None,
    before: dict | None = None,
    after: dict | None = None,
    ip: str | None = None,
    office_id: int | None = None,
) -> None:
    db.add(
        AuditLog(
            office_id=office_id or (user.office_id if user else None),
            company_id=company_id,
            user_id=user.id if user else None,
            action=action,
            entity=entity,
            entity_id=str(entity_id) if entity_id is not None else None,
            before=_jsonable(before) if before else None,
            after=_jsonable(after) if after else None,
            ip=ip,
        )
    )
