"""Primitivas de segurança: senhas, tokens de sessão e criptografia de campos sensíveis."""
import hashlib
import hmac
import secrets

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.types import String, TypeDecorator

from app.config import get_settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode())
    except ValueError:
        return False


def validate_password_strength(password: str) -> None:
    if len(password) < 10:
        raise ValueError("A senha deve ter pelo menos 10 caracteres.")
    if not any(c.isdigit() for c in password) or not any(c.isalpha() for c in password):
        raise ValueError("A senha deve conter letras e números.")


def new_session_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def blind_index(value: str) -> str:
    """Índice cego (HMAC-SHA256 com chave derivada da chave mestra): permite buscar/garantir unicidade
    de um dado criptografado (ex.: CPF) sem guardá-lo em claro nem em hash simples, que seria reversível por força bruta."""
    key = hashlib.sha256(b"ci-blind-index:" + get_settings().encryption_key.encode()).digest()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def _fernet() -> Fernet:
    key = get_settings().encryption_key
    if not key:
        raise RuntimeError(
            "CI_ENCRYPTION_KEY não configurada. Gere uma com "
            "`python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`."
        )
    return Fernet(key.encode())


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt_bytes(token: bytes) -> bytes:
    return _fernet().decrypt(token)


class EncryptedString(TypeDecorator):
    """Coluna texto criptografada em repouso (Fernet/AES-128-CBC + HMAC-SHA256)."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None or value == "":
            return value
        return _fernet().encrypt(value.encode()).decode()

    def process_result_value(self, value, dialect):
        if value is None or value == "":
            return value
        try:
            return _fernet().decrypt(value.encode()).decode()
        except InvalidToken:
            raise RuntimeError("Falha ao descriptografar campo sensível: chave incorreta.")
