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
    # eSocial: arquivo com as autoridades certificadoras (ICP-Brasil) que assinam os servidores do eSocial, quando o
    # sistema operacional não as reconhece. Vazio = usar as do sistema. Nunca desativar a verificação TLS.
    esocial_ca_bundle: str = ""
    nfse_ca_bundle: str = ""  # cadeia ICP-Brasil para o Ambiente Nacional da NFS-e (opcional; usa a do eSocial se vazio)
    # Consulta automática dos lotes enviados (segundos; 0 desliga).
    esocial_poll_seconds: int = 120
    # Importação do eSocial: busca executada na própria requisição (só para testes) em vez de segundo plano.
    esocial_import_sync: bool = False
    esocial_download_daily_limit: int = 10  # acessos por dia por empregador (manual do eSocial, 7.7.7)
    pfx_max_bytes: int = 64 * 1024
    # Endereço do sistema usado nos links enviados por e-mail (o escritório pode trocar na tela de configurações).
    public_url: str = "http://localhost:3000"
    # Backups automáticos: pasta padrão, programa pg_dump (vazio = procurar no PATH) e arquivo da chave a copiar junto.
    backup_dir: str = ""
    pg_bin: str = ""
    key_file: str = ""
    backup_check_seconds: int = 300  # de quanto em quanto tempo ver se há backup a fazer (0 desliga)


@lru_cache
def get_settings() -> Settings:
    return Settings()
