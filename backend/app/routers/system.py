"""Administração do sistema: e-mail (SMTP), política de MFA, alertas de segurança, backups e chave do assistente de IA."""
import datetime as dt
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import client_ip, require_office
from app.models import BackupRun, SecurityAlert, User
from app.services import alerts, assistant, backup, mailer
from app.services.common import DomainError, audit

router = APIRouter(prefix="/api/system", tags=["sistema"])


def _settings_out(db: Session, st) -> dict:
    accepted = db.get(User, st.ai_accepted_by) if st.ai_accepted_by else None
    return {
        "email": {"endereco_sistema": st.public_url or get_settings().public_url, "servidor": st.smtp_host, "porta": st.smtp_port,
                  "seguranca": st.smtp_security, "usuario": st.smtp_user, "senha_configurada": bool(st.smtp_password),
                  "remetente": st.smtp_from, "remetente_nome": st.smtp_from_name, "configurado": mailer.configured(st),
                  "testado_em": st.smtp_verified_at, "opcoes_seguranca": mailer.SECURITY},
        "seguranca": {"mfa_obrigatorio": st.mfa_required, "alertar_administradores": st.alert_admins},
        "assistente": {"ativo": st.ai_enabled, "chave_configurada": bool(st.ai_api_key), "modelo": st.ai_model or assistant.DEFAULT_MODEL,
                       "aceito_por": accepted.name if accepted else None, "aceito_em": st.ai_accepted_at,
                       "disponivel": assistant.available(st)},
    }


@router.get("/settings")
def get_system_settings(user: User = Depends(require_office("sistema.configurar")), db: Session = Depends(get_db)):
    st = mailer.settings_for(db, user.office_id)
    db.commit()
    return _settings_out(db, st)


class EmailIn(BaseModel):
    endereco_sistema: str = Field(min_length=8, max_length=300)
    servidor: str | None = Field(None, max_length=200)
    porta: int | None = Field(None, ge=1, le=65535)
    seguranca: str = "STARTTLS"
    usuario: str | None = Field(None, max_length=200)
    senha: str | None = Field(None, max_length=500)  # None = manter a atual; "" = apagar
    remetente: EmailStr | None = None
    remetente_nome: str | None = Field(None, max_length=120)


@router.put("/settings/email")
def set_email(body: EmailIn, request: Request, user: User = Depends(require_office("sistema.configurar")), db: Session = Depends(get_db)):
    if body.seguranca not in mailer.SECURITY:
        raise DomainError("Tipo de segurança inválido.")
    url = body.endereco_sistema.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise DomainError("O endereço do sistema deve começar com http:// ou https://.")
    st = mailer.settings_for(db, user.office_id)
    before = {"servidor": st.smtp_host, "porta": st.smtp_port, "seguranca": st.smtp_security, "usuario": st.smtp_user,
              "remetente": st.smtp_from, "endereco": st.public_url}
    changed = (body.servidor or None) != st.smtp_host or body.porta != st.smtp_port or body.usuario != st.smtp_user or body.senha is not None
    st.public_url, st.smtp_host, st.smtp_port, st.smtp_security = url, (body.servidor or "").strip() or None, body.porta, body.seguranca
    st.smtp_user = (body.usuario or "").strip() or None
    st.smtp_from, st.smtp_from_name = body.remetente, (body.remetente_nome or "").strip() or None
    if body.senha is not None:
        st.smtp_password = body.senha or None
    if changed:
        st.smtp_verified_at = None
    audit(db, user, "sistema.email", "office_settings", user.office_id, ip=client_ip(request), before=before,
          after={"servidor": st.smtp_host, "porta": st.smtp_port, "seguranca": st.smtp_security, "usuario": st.smtp_user,
                 "remetente": st.smtp_from, "endereco": st.public_url, "senha_alterada": body.senha is not None})
    db.commit()
    return _settings_out(db, st)


@router.post("/settings/email/test")
def test_email(request: Request, user: User = Depends(require_office("sistema.configurar")), db: Session = Depends(get_db)):
    st = mailer.settings_for(db, user.office_id)
    mailer.send(st, user.email, "Teste de e-mail - Contábil Inteligente",
                f"Olá, {user.name}.\n\nEste é um e-mail de teste. Se chegou, a recuperação de senha e os alertas de segurança por "
                "e-mail já funcionam.\n\nContábil Inteligente")
    st.smtp_verified_at = dt.datetime.now(dt.timezone.utc)
    audit(db, user, "sistema.email_teste", "office_settings", user.office_id, ip=client_ip(request))
    db.commit()
    return {"ok": True, "enviado_para": user.email}


class SecurityIn(BaseModel):
    mfa_obrigatorio: bool
    alertar_administradores: bool = True


@router.put("/settings/security")
def set_security(body: SecurityIn, request: Request, user: User = Depends(require_office("sistema.configurar")),
                 db: Session = Depends(get_db)):
    st = mailer.settings_for(db, user.office_id)
    if body.mfa_obrigatorio and not user.mfa_secret:
        raise DomainError("Ative a verificação em duas etapas na sua conta (Minha conta) antes de exigi-la de todos.")
    before = {"mfa_obrigatorio": st.mfa_required, "alertar_administradores": st.alert_admins}
    st.mfa_required, st.alert_admins = body.mfa_obrigatorio, body.alertar_administradores
    audit(db, user, "sistema.seguranca", "office_settings", user.office_id, ip=client_ip(request), before=before,
          after={"mfa_obrigatorio": st.mfa_required, "alertar_administradores": st.alert_admins})
    db.commit()
    return _settings_out(db, st)


class AiIn(BaseModel):
    ativo: bool
    chave: str | None = Field(None, max_length=300)  # None = manter; "" = apagar
    modelo: str | None = Field(None, max_length=80)
    aceite: bool = False


@router.put("/settings/ai")
def set_ai(body: AiIn, request: Request, user: User = Depends(require_office("sistema.configurar")), db: Session = Depends(get_db)):
    st = mailer.settings_for(db, user.office_id)
    if body.chave is not None:
        key = body.chave.strip()
        if key and not key.startswith("sk-ant-"):
            raise DomainError("A chave da API da Anthropic começa com sk-ant-.")
        st.ai_api_key = key or None
    model = (body.modelo or "").strip()
    if model and not all(ch.isalnum() or ch in "-._[]" for ch in model):
        raise DomainError("Nome de modelo inválido.")
    st.ai_model = model or None
    if body.ativo:
        if not st.ai_api_key:
            raise DomainError("Informe a chave da API da Anthropic para ativar o assistente.")
        if not body.aceite and not st.ai_accepted_at:
            raise DomainError("Para ativar, confirme que está ciente de que as perguntas e os dados consultados são enviados à "
                              "Anthropic.")
        if not st.ai_accepted_at:
            st.ai_accepted_by, st.ai_accepted_at = user.id, dt.datetime.now(dt.timezone.utc)
    st.ai_enabled = body.ativo
    audit(db, user, "sistema.assistente", "office_settings", user.office_id, ip=client_ip(request),
          after={"ativo": st.ai_enabled, "modelo": st.ai_model, "chave_alterada": body.chave is not None})
    db.commit()
    return _settings_out(db, st)


@router.post("/settings/ai/test")
def test_ai(user: User = Depends(require_office("sistema.configurar")), db: Session = Depends(get_db)):
    import anthropic

    st = mailer.settings_for(db, user.office_id)
    if not st.ai_api_key:
        raise DomainError("Informe a chave da API primeiro.")
    try:
        resp = assistant._client_factory(st.ai_api_key).messages.create(
            model=st.ai_model or assistant.DEFAULT_MODEL, max_tokens=200,
            messages=[{"role": "user", "content": "Responda apenas: OK"}])
    except anthropic.AnthropicError as ex:
        raise assistant._api_error(ex) from None
    return {"ok": True, "modelo": getattr(resp, "model", None)}


# ------------------------------------------------------------------ alertas do escritório


@router.get("/alerts")
def office_alerts(only_unread: bool = False, user: User = Depends(require_office("usuarios.gerenciar")), db: Session = Depends(get_db)):
    stmt = select(SecurityAlert).where(SecurityAlert.office_id == user.office_id)
    if only_unread:
        stmt = stmt.where(SecurityAlert.read_at.is_(None))
    rows = db.scalars(stmt.order_by(SecurityAlert.id.desc()).limit(300)).all()
    users = {u.id: u for u in db.scalars(select(User).where(User.office_id == user.office_id))}
    return [alerts.out(a, users) for a in rows]


@router.post("/alerts/{alert_id}/read")
def office_alert_read(alert_id: int, user: User = Depends(require_office("usuarios.gerenciar")), db: Session = Depends(get_db)):
    a = db.get(SecurityAlert, alert_id)
    if a is None or a.office_id != user.office_id:
        raise HTTPException(404, "Alerta não encontrado.")
    a.read_at = a.read_at or dt.datetime.now(dt.timezone.utc)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ backups


def _backup_out(db: Session, s) -> dict:
    runs = db.scalars(select(BackupRun).order_by(BackupRun.id.desc()).limit(60)).all()
    key = get_settings().key_file
    return {"config": {"ativo": s.enabled, "hora": s.hour, "manter": s.keep, "pasta": s.folder or "", "copiar_chave": s.include_key},
            "pasta_padrao": str(backup.default_folder()), "pasta_atual": str(backup.folder_of(s)),
            "arquivo_chave": key or None, "proximo_devido": backup.due(db), "execucoes": [backup.out(r) for r in runs]}


@router.get("/backups")
def list_backups(user: User = Depends(require_office("sistema.configurar")), db: Session = Depends(get_db)):
    s = backup.settings(db)
    db.commit()
    return _backup_out(db, s)


class BackupSettingsIn(BaseModel):
    ativo: bool
    hora: int = Field(ge=0, le=23)
    manter: int = Field(ge=1, le=365)
    pasta: str | None = Field(None, max_length=500)
    copiar_chave: bool = True


@router.put("/backups/settings")
def set_backups(body: BackupSettingsIn, request: Request, user: User = Depends(require_office("sistema.configurar")),
                db: Session = Depends(get_db)):
    s = backup.settings(db)
    before = {"ativo": s.enabled, "hora": s.hour, "manter": s.keep, "pasta": s.folder, "copiar_chave": s.include_key}
    folder = (body.pasta or "").strip()
    s.folder = str(backup.validate_folder(folder)) if folder else None
    s.enabled, s.hour, s.keep, s.include_key = body.ativo, body.hora, body.manter, body.copiar_chave
    backup.audit_settings(db, user, before, s, client_ip(request))
    db.commit()
    return _backup_out(db, s)


@router.post("/backups/run")
def run_backup_now(request: Request, user: User = Depends(require_office("sistema.configurar")), db: Session = Depends(get_db)):
    run = backup.run_backup(db, "MANUAL", user)
    audit(db, user, "backup.executar", "backup_run", run.id, ip=client_ip(request), after={"situacao": run.status, "arquivo": run.file_name})
    db.commit()
    if run.status == "ERRO":
        raise DomainError(f"O backup falhou: {run.message}", status_code=500, code="backup_falhou")
    return backup.out(run)


@router.get("/backups/{run_id}/download")
def download_backup(run_id: int, request: Request, user: User = Depends(require_office("sistema.configurar")),
                    db: Session = Depends(get_db)):
    r = db.get(BackupRun, run_id)
    if r is None:
        raise HTTPException(404, "Backup não encontrado.")
    p: Path = backup.file_path(r)
    audit(db, user, "backup.baixar", "backup_run", r.id, ip=client_ip(request), after={"arquivo": r.file_name})
    db.commit()
    return FileResponse(p, media_type="application/octet-stream", filename=r.file_name)
