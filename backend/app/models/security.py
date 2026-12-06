"""Segurança e sistema: MFA, recuperação de senha, alertas, configurações do escritório, backups e assistente de IA."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.identity import JSONType
from app.security import EncryptedString


class MfaRecoveryCode(Base):
    """Código de recuperação do MFA (uso único). Só o hash é guardado; o código é mostrado uma vez ao usuário."""

    __tablename__ = "mfa_recovery_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginChallenge(Base):
    """Etapa intermediária do login: senha conferida, aguardando o código do autenticador."""

    __tablename__ = "login_challenges"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))


class PasswordReset(Base):
    """Pedido de redefinição de senha por e-mail. O token só existe no link enviado; aqui fica o hash."""

    __tablename__ = "password_resets"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))


class SecurityAlert(Base):
    """Alerta de atividade suspeita (novo acesso, bloqueio por tentativas, MFA desativado...)."""

    __tablename__ = "security_alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    severity: Mapped[str] = mapped_column(String(10))  # INFO | ALERTA | CRITICO
    message: Mapped[str] = mapped_column(String(500))
    data: Mapped[dict | None] = mapped_column(JSONType)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OfficeSettings(Base):
    """Configurações do escritório: e-mail (SMTP), política de MFA e assistente de IA. Segredos ficam criptografados."""

    __tablename__ = "office_settings"
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), primary_key=True)
    public_url: Mapped[str | None] = mapped_column(String(300))  # endereço usado nos links enviados por e-mail
    smtp_host: Mapped[str | None] = mapped_column(String(200))
    smtp_port: Mapped[int | None] = mapped_column(Integer)
    smtp_security: Mapped[str] = mapped_column(String(10), default="STARTTLS")  # STARTTLS | SSL | NENHUMA
    smtp_user: Mapped[str | None] = mapped_column(String(200))
    smtp_password: Mapped[str | None] = mapped_column(EncryptedString(1000))
    smtp_from: Mapped[str | None] = mapped_column(String(254))
    smtp_from_name: Mapped[str | None] = mapped_column(String(120))
    smtp_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mfa_required: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_admins: Mapped[bool] = mapped_column(Boolean, default=True)  # e-mail aos administradores nos alertas críticos
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_api_key: Mapped[str | None] = mapped_column(EncryptedString(1000))
    ai_model: Mapped[str | None] = mapped_column(String(80))
    ai_accepted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    ai_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class BackupSettings(Base):
    """Agenda dos backups automáticos (uma linha: o backup copia o banco inteiro)."""

    __tablename__ = "backup_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    hour: Mapped[int] = mapped_column(Integer, default=12)  # hora local do dia para o backup
    keep: Mapped[int] = mapped_column(Integer, default=14)  # quantos backups automáticos manter
    folder: Mapped[str | None] = mapped_column(String(500))  # vazio = pasta padrão (backups/ da instalação)
    include_key: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class BackupRun(Base):
    __tablename__ = "backup_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # AUTOMATICO | MANUAL
    status: Mapped[str] = mapped_column(String(12))  # EXECUTANDO | OK | ERRO
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    folder: Mapped[str | None] = mapped_column(String(500))
    file_name: Mapped[str | None] = mapped_column(String(200))
    size: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    key_file: Mapped[str | None] = mapped_column(String(200))
    message: Mapped[str | None] = mapped_column(String(1000))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # apagado pela retenção


class AiConversation(Base):
    __tablename__ = "ai_conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"))
    title: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class AiMessage(Base):
    """Mensagem da conversa. `content` guarda os blocos trocados com a API (texto, chamadas e resultados de ferramentas)."""

    __tablename__ = "ai_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("ai_conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # user | assistant
    content: Mapped[list] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    usage: Mapped[dict | None] = mapped_column(JSONType)


class AiAction(Base):
    """Alteração proposta pelo assistente. Só é executada quando o usuário confirma, com as permissões dele."""

    __tablename__ = "ai_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("ai_conversations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSONType)
    summary: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="PENDENTE")  # PENDENTE | CONFIRMADA | DESCARTADA | FALHOU
    result: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
