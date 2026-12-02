"""MFA por aplicativo autenticador (TOTP, RFC 6238: HMAC-SHA1, 6 dígitos, 30 segundos) e códigos de recuperação."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import datetime, timezone
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MfaRecoveryCode, User
from app.security import hash_token

STEP = 30
DIGITS = 6
WINDOW = 1  # aceita o intervalo anterior e o seguinte (relógio do celular adiantado ou atrasado)
ISSUER = "Contábil Inteligente"
RECOVERY_COUNT = 10


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    s = secret.upper().replace(" ", "")
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    o = digest[-1] & 0x0F
    n = (struct.unpack(">I", digest[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS
    return str(n).zfill(DIGITS)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP)


def match(secret: str, code: str, now: float | None = None, last_step: int | None = None) -> int | None:
    """Devolve o intervalo em que o código vale, ou None. Um intervalo já usado não vale de novo."""
    code = "".join(c for c in (code or "") if c.isdigit())
    if len(code) != DIGITS:
        return None
    base = current_step(now)
    for step in range(base - WINDOW, base + WINDOW + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, account: str) -> str:
    label = quote(f"{ISSUER}:{account}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def qr_svg(data: str) -> str:
    import segno

    return segno.make(data, error="m").svg_inline(scale=5, border=2, dark="#0f1f3d", light="#ffffff")


def verify_user_code(user: User, code: str) -> bool:
    """Confere o código do autenticador e registra o intervalo usado (o chamador grava a transação)."""
    if not user.mfa_secret:
        return False
    step = match(user.mfa_secret, code, last_step=user.mfa_last_step)
    if step is None:
        return False
    user.mfa_last_step = step
    return True


def _norm_recovery(code: str) -> str:
    return "".join(c for c in (code or "").upper() if c.isalnum())


def new_recovery_codes(db: Session, user: User) -> list[str]:
    """Troca todos os códigos de recuperação do usuário. Os novos só aparecem nesta resposta."""
    for old in db.scalars(select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None))):
        old.used_at = datetime.now(timezone.utc)
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sem 0/O e 1/I
    codes = []
    for _ in range(RECOVERY_COUNT):
        raw = "".join(secrets.choice(alphabet) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
        db.add(MfaRecoveryCode(user_id=user.id, code_hash=hash_token("mfa:" + raw)))
    return codes


def use_recovery_code(db: Session, user: User, code: str) -> bool:
    norm = _norm_recovery(code)
    if len(norm) != 10:
        return False
    row = db.scalar(select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None),
                                                  MfaRecoveryCode.code_hash == hash_token("mfa:" + norm)))
    if row is None:
        return False
    row.used_at = datetime.now(timezone.utc)
    return True


def remaining_recovery_codes(db: Session, user: User) -> int:
    return len(db.scalars(select(MfaRecoveryCode.id).where(MfaRecoveryCode.user_id == user.id,
                                                           MfaRecoveryCode.used_at.is_(None))).all())


def disable(db: Session, user: User) -> None:
    user.mfa_secret = None
    user.mfa_pending_secret = None
    user.mfa_enabled_at = None
    user.mfa_last_step = None
    for old in db.scalars(select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None))):
        old.used_at = datetime.now(timezone.utc)
