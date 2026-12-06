"""Envio de e-mail pelo servidor SMTP do escritório (Gmail, Outlook, provedor próprio...).

Nada é simulado: sem SMTP configurado, as funções que dependem de e-mail avisam que o envio não está disponível.
A senha do SMTP fica criptografada e nunca volta para o navegador.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from sqlalchemy.orm import Session

from app.models import OfficeSettings
from app.services.common import DomainError

log = logging.getLogger("contabil.mail")
TIMEOUT = 20
SECURITY = {"STARTTLS": "STARTTLS (porta 587)", "SSL": "SSL/TLS (porta 465)", "NENHUMA": "Sem criptografia (somente rede interna)"}


def settings_for(db: Session, office_id: int) -> OfficeSettings:
    s = db.get(OfficeSettings, office_id)
    if s is None:
        s = OfficeSettings(office_id=office_id, smtp_security="STARTTLS", mfa_required=False, alert_admins=True, ai_enabled=False)
        db.add(s)
        db.flush()
    return s


def configured(s: OfficeSettings | None) -> bool:
    return bool(s and s.smtp_host and s.smtp_port and s.smtp_from)


def _connect(s: OfficeSettings) -> smtplib.SMTP:
    ctx = ssl.create_default_context()
    if s.smtp_security == "SSL":
        conn: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=TIMEOUT, context=ctx)
    else:
        conn = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=TIMEOUT)
        conn.ehlo()
        if s.smtp_security == "STARTTLS":
            conn.starttls(context=ctx)
            conn.ehlo()
    if s.smtp_user:
        conn.login(s.smtp_user, s.smtp_password or "")
    return conn


def send(s: OfficeSettings, to: list[str] | str, subject: str, text: str,
         attachments: list[tuple[str, bytes, str, str]] | None = None) -> None:
    """Envia de fato. Levanta DomainError com mensagem clara quando o servidor recusa."""
    if not configured(s):
        raise DomainError("O envio de e-mail não está configurado. Peça ao administrador para configurar o SMTP em Administração › "
                          "Segurança e sistema.", code="smtp_nao_configurado")
    to = [to] if isinstance(to, str) else to
    msg = EmailMessage()
    msg["From"] = formataddr((s.smtp_from_name or "Contábil Inteligente", s.smtp_from))
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=s.smtp_from.split("@")[-1])
    msg.set_content(text)
    for name, data, maintype, subtype in attachments or []:
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    try:
        with _connect(s) as conn:
            conn.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise DomainError("O servidor de e-mail recusou o usuário ou a senha do SMTP. No Gmail e no Outlook use uma "
                          "\"senha de app\".", code="smtp_autenticacao") from None
    except (smtplib.SMTPException, OSError, ssl.SSLError) as ex:
        log.warning("Falha ao enviar e-mail: %s", type(ex).__name__)
        raise DomainError(f"Não foi possível enviar o e-mail ({type(ex).__name__}: {str(ex)[:200]}). Confira servidor, porta e "
                          "segurança.", code="smtp_falha") from None


def try_send(s: OfficeSettings | None, to: list[str] | str, subject: str, text: str) -> bool:
    """Envio de avisos: falha não interrompe a operação (fica registrado no log)."""
    if not configured(s) or not to:
        return False
    try:
        send(s, to, subject, text)
        return True
    except DomainError as ex:
        log.warning("Aviso por e-mail não enviado: %s", ex.code)
        return False
