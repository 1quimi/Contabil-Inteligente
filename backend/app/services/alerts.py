"""Alertas de atividade suspeita: ficam registrados no sistema e, com SMTP configurado, vão por e-mail."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Role, SecurityAlert, User, UserSession
from app.services import mailer

KINDS = {
    "novo_acesso": "Acesso de um navegador novo",
    "bloqueio": "Conta bloqueada por tentativas inválidas",
    "tentativas_ip": "Muitas tentativas de login do mesmo endereço",
    "mfa_desativado": "Verificação em duas etapas desativada",
    "mfa_recuperacao": "Código de recuperação usado",
    "mfa_redefinido": "Verificação em duas etapas redefinida pelo administrador",
    "senha_redefinida": "Senha redefinida",
    "senha_alterada": "Senha alterada",
    "backup_falhou": "Backup automático falhou",
    "email_falhou": "Falha no envio de e-mail",
}
IP_WINDOW = timedelta(minutes=15)
IP_THRESHOLD = 10


def _admins(db: Session, office_id: int) -> list[User]:
    return list(db.scalars(select(User).where(User.office_id == office_id, User.role == Role.ADMIN, User.is_active.is_(True))))


def raise_alert(db: Session, office_id: int, kind: str, message: str, *, user: User | None = None, severity: str = "ALERTA",
                ip: str | None = None, data: dict | None = None, email_user: bool = True, email_admins: bool = False) -> SecurityAlert:
    a = SecurityAlert(office_id=office_id, user_id=user.id if user else None, kind=kind, severity=severity, message=message[:500],
                      ip=ip, data=data)
    db.add(a)
    db.flush()
    s = db.get(mailer.OfficeSettings, office_id)
    to: list[str] = []
    if email_user and user is not None:
        to.append(user.email)
    if email_admins and (s is None or s.alert_admins):
        to += [u.email for u in _admins(db, office_id) if u.email not in to]
    if to and mailer.configured(s):
        quando = datetime.now(timezone.utc).astimezone().strftime("%d/%m/%Y %H:%M")
        corpo = (f"{message}\n\nQuando: {quando}\n" + (f"Endereço IP: {ip}\n" if ip else "")
                 + "\nSe foi você, nenhuma ação é necessária. Se não reconhece esta atividade, altere sua senha, encerre as "
                   "sessões abertas em Minha conta e avise o administrador do escritório.\n\nContábil Inteligente")
        if mailer.try_send(s, to, f"[Contábil Inteligente] {KINDS.get(kind, 'Alerta de segurança')}", corpo):
            a.emailed_at = datetime.now(timezone.utc)
    return a


def check_new_device(db: Session, user: User, user_agent: str | None, ip: str | None) -> None:
    """Chamado antes de criar a sessão do login: alerta se o navegador nunca foi usado por este usuário."""
    previous = db.scalars(select(UserSession.user_agent).where(UserSession.user_id == user.id).limit(500)).all()
    if not previous:
        return  # primeiro acesso da conta
    if (user_agent or "")[:300] in set(previous):
        return
    raise_alert(db, user.office_id, "novo_acesso", f"Novo acesso à conta {user.email} a partir de um navegador ou computador "
                f"que não tinha sido usado antes ({_browser(user_agent)}).", user=user, ip=ip,
                data={"navegador": (user_agent or "")[:300]})


def check_ip_attempts(db: Session, office_id: int, ip: str | None) -> None:
    """Muitas falhas de login do mesmo IP (em contas diferentes ou não) em 15 minutos: avisa os administradores, 1 vez por hora."""
    if not ip:
        return
    now = datetime.now(timezone.utc)
    n = db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.ip == ip, AuditLog.action.in_(("login.falha", "login.bloqueio_aplicado", "login.mfa_falha")),
        AuditLog.created_at >= now - IP_WINDOW)) or 0
    if n < IP_THRESHOLD:
        return
    recent = db.scalar(select(SecurityAlert.id).where(SecurityAlert.office_id == office_id, SecurityAlert.kind == "tentativas_ip",
                                                      SecurityAlert.ip == ip, SecurityAlert.created_at >= now - timedelta(hours=1)))
    if recent:
        return
    raise_alert(db, office_id, "tentativas_ip", f"{n} tentativas de login inválidas do endereço {ip} nos últimos 15 minutos.",
                severity="CRITICO", ip=ip, email_user=False, email_admins=True, data={"tentativas": n})


def _browser(ua: str | None) -> str:
    ua = ua or ""
    nav = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                               ("Safari/", "Safari")) if k in ua), "navegador desconhecido")
    so = next((n for k, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("Mac OS", "macOS"),
                              ("Linux", "Linux")) if k in ua), "")
    return f"{nav} {('no ' + so) if so else ''}".strip()


def out(a: SecurityAlert, users: dict[int, User] | None = None) -> dict:
    u = (users or {}).get(a.user_id) if a.user_id else None
    return {"id": a.id, "tipo": a.kind, "tipo_nome": KINDS.get(a.kind, a.kind), "gravidade": a.severity, "mensagem": a.message,
            "ip": a.ip, "criado_em": a.created_at, "lido_em": a.read_at, "enviado_por_email": a.emailed_at is not None,
            "usuario": {"id": u.id, "nome": u.name, "email": u.email} if u else None}
