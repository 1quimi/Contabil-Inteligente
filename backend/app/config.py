from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="CI_", extra="ignore")

    database_url: str = "postgresql+psycopg://contabil:contabil@localhost:5432/contabil"
    # Chave mestra (Fernet, base64 urlsafe 32 bytes) para criptografia de dados sensíveis.
    # Em produção deve vir de um cofre de segredos; nunca versionar.
    encryption_key: str = ""
    session_ttl_minutes: int = 60 * 8
    session_idle_minutes: int = 60
    cookie_secure: bool = False
    cookie_name: str = "ci_session"
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    ofx_max_bytes: int = 5 * 1024 * 1024
    cors_origins: list[str] = ["http://localhost:3000"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
