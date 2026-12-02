from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import client_ip, company_role, current_user
from app.models import Company, LoginChallenge, Office, PasswordReset, Role, SecurityAlert, User, UserSession
from app.security import hash_password, hash_token, new_session_token, validate_password_strength, verify_password
from app.services import alerts, mailer, mfa
from app.services.common import DomainError, audit, only_digits, valid_cnpj
from app.services.permissions import ROLE_LABELS, ROLE_PERMISSIONS

router = APIRouter(prefix="/api/auth", tags=["autenticação"])


class SetupIn(BaseModel):
    office_name: str = Field(min_length=2, max_length=200)
    office_cnpj: str | None = None
    name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


class MfaLoginIn(BaseModel):
    challenge: str = Field(min_length=20, max_length=200)
    code: str = Field(min_length=6, max_length=20)


class PasswordIn(BaseModel):
    password: str


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class PasswordCodeIn(BaseModel):
    password: str
    code: str = Field(min_length=6, max_length=20)


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str


CHALLENGE_MINUTES = 5
CHALLENGE_ATTEMPTS = 5
RESET_MINUTES = 30
RESETS_PER_HOUR = 3


def _start_session(db: Session, user: User, request: Request, response: Response, check_device: bool = False) -> None:
    s = get_settings()
    if check_device:
        alerts.check_new_device(db, user, request.headers.get("user-agent"), client_ip(request))
    token = new_session_token()
    now = datetime.now(timezone.utc)
    db.add(UserSession(user_id=user.id, token_hash=hash_token(token), expires_at=now + timedelta(minutes=s.session_ttl_minutes),
                       last_seen_at=now, ip=client_ip(request), user_agent=(request.headers.get("user-agent") or "")[:300]))
    response.set_cookie(s.cookie_name, token, httponly=True, secure=s.cookie_secure, samesite="strict",
                        max_age=s.session_ttl_minutes * 60, path="/")


@router.get("/status")
def status(db: Session = Depends(get_db)):
    """Indica se o sistema já foi configurado (existe algum usuário)."""
    return {"configurado": (db.scalar(select(func.count()).select_from(User)) or 0) > 0}


@router.post("/setup", status_code=201)
def setup(body: SetupIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Primeira configuração: cria o escritório e o administrador geral. Só funciona com o banco vazio."""
    if db.scalar(select(func.count()).select_from(User)):
        raise HTTPException(409, "O sistema já foi configurado.")
    try:
        validate_password_strength(body.password)
    except ValueError as e:
        raise DomainError(str(e))
    cnpj = only_digits(body.office_cnpj) or None
    if cnpj and not valid_cnpj(cnpj):
        raise DomainError("CNPJ do escritório inválido.")
    office = Office(name=body.office_name.strip(), cnpj=cnpj)
    db.add(office)
    db.flush()
    user = User(office_id=office.id, name=body.name.strip(), email=body.email.lower(), password_hash=hash_password(body.password),
                role=Role.ADMIN, is_active=True)
    db.add(user)
    db.flush()
    audit(db, user, "sistema.configurar", "office", office.id, ip=client_ip(request), after={"escritorio": office.name})
    _start_session(db, user, request, response)
    db.commit()
    return {"ok": True}


def _login_failed(db: Session, user: User, request: Request, action: str) -> None:
    s = get_settings()
    now = datetime.now(timezone.utc)
    user.failed_logins += 1
    if user.failed_logins >= s.max_failed_logins:
        user.locked_until = now + timedelta(minutes=s.lockout_minutes)
        user.failed_logins = 0
        audit(db, user, "login.bloqueio_aplicado", "user", user.id, ip=client_ip(request))
        alerts.raise_alert(db, user.office_id, "bloqueio", f"A conta {user.email} foi bloqueada por {s.lockout_minutes} minutos "
                           f"depois de {s.max_failed_logins} tentativas inválidas"
                           + (" de código de verificação." if action == "login.mfa_falha" else " de senha."),
                           user=user, severity="CRITICO", ip=client_ip(request), email_admins=True)
    else:
        audit(db, user, action, "user", user.id, ip=client_ip(request))
    db.flush()
    alerts.check_ip_attempts(db, user.office_id, client_ip(request))


def _complete_login(db: Session, user: User, request: Request, response: Response) -> dict:
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = datetime.now(timezone.utc)
    _start_session(db, user, request, response, check_device=True)
    audit(db, user, "login.sucesso", "user", user.id, ip=client_ip(request))
    return {"ok": True, "must_change_password": user.must_change_password}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    generic = HTTPException(401, "E-mail ou senha inválidos.")
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    now = datetime.now(timezone.utc)
    if user is None:
        verify_password(body.password, "$2b$12$" + "x" * 53)  # tempo constante
        raise generic
    if user.locked_until and user.locked_until > now:
        audit(db, user, "login.bloqueado", "user", user.id, ip=client_ip(request))
        db.commit()
        raise HTTPException(423, "Conta temporariamente bloqueada por tentativas inválidas. Tente novamente mais tarde.")
    if not user.is_active or not verify_password(body.password, user.password_hash):
        _login_failed(db, user, request, "login.falha")
        db.commit()
        raise generic
    if user.mfa_secret:
        token = new_session_token()
        db.add(LoginChallenge(user_id=user.id, token_hash=hash_token(token), expires_at=now + timedelta(minutes=CHALLENGE_MINUTES),
                              attempts=0, ip=client_ip(request)))
        audit(db, user, "login.senha_ok", "user", user.id, ip=client_ip(request), after={"aguardando": "codigo_mfa"})
        db.commit()
        return {"ok": False, "mfa_required": True, "challenge": token}
    out = _complete_login(db, user, request, response)
    db.commit()
    return out


@router.post("/login/mfa")
def login_mfa(body: MfaLoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Segunda etapa do login: código do aplicativo autenticador ou um código de recuperação."""
    now = datetime.now(timezone.utc)
    ch = db.scalar(select(LoginChallenge).where(LoginChallenge.token_hash == hash_token(body.challenge)))
    if ch is None or ch.used_at is not None or ch.expires_at < now or ch.attempts >= CHALLENGE_ATTEMPTS:
        raise HTTPException(401, "A verificação expirou. Entre com o e-mail e a senha novamente.")
    user = db.get(User, ch.user_id)
    if user is None or not user.is_active or not user.mfa_secret:
        raise HTTPException(401, "A verificação expirou. Entre com o e-mail e a senha novamente.")
    if user.locked_until and user.locked_until > now:
        raise HTTPException(423, "Conta temporariamente bloqueada por tentativas inválidas. Tente novamente mais tarde.")
    ch.attempts += 1
    code = body.code.strip()
    digits = "".join(c for c in code if c.isdigit())
    used_recovery = False
    if len(digits) == mfa.DIGITS and len(code.replace(" ", "")) == mfa.DIGITS:
        ok = mfa.verify_user_code(user, digits)
    else:
        ok = used_recovery = mfa.use_recovery_code(db, user, code)
    if not ok:
        _login_failed(db, user, request, "login.mfa_falha")
        db.commit()
        raise HTTPException(401, "Código inválido." + (" Entre com o e-mail e a senha novamente." if ch.attempts >= CHALLENGE_ATTEMPTS else ""))
    ch.used_at = now
    out = _complete_login(db, user, request, response)
    if used_recovery:
        restantes = mfa.remaining_recovery_codes(db, user)
        audit(db, user, "mfa.codigo_recuperacao", "user", user.id, ip=client_ip(request), after={"restantes": restantes})
        alerts.raise_alert(db, user.office_id, "mfa_recuperacao", f"Um código de recuperação foi usado para entrar na conta "
                           f"{user.email}. Restam {restantes}.", user=user, ip=client_ip(request))
    db.commit()
    return out


@router.post("/logout")
def logout(request: Request, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    sess = db.get(UserSession, request.state.session_id)
    sess.revoked_at = datetime.now(timezone.utc)
    audit(db, user, "logout", "user", user.id, ip=client_ip(request))
    db.commit()
    response.delete_cookie(get_settings().cookie_name, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    companies = []
    for c in db.scalars(select(Company).where(Company.office_id == user.office_id, Company.is_active.is_(True)).order_by(Company.razao_social)):
        role = company_role(db, user, c)
        if role:
            companies.append({"id": c.id, "razao_social": c.razao_social, "nome_fantasia": c.nome_fantasia, "cnpj": c.cnpj,
                              "papel": role.value, "permissoes": sorted(ROLE_PERMISSIONS[role])})
    return {
        "id": user.id, "nome": user.name, "email": user.email, "papel": user.role.value, "papel_nome": ROLE_LABELS[user.role],
        "escritorio": user.office.name, "permissoes": sorted(ROLE_PERMISSIONS[user.role]),
        "must_change_password": user.must_change_password, "empresas": companies,
        "mfa_ativo": user.mfa_secret is not None, "mfa_obrigatorio": _mfa_required(db, user),
        "alertas_nao_lidos": db.scalar(select(func.count()).select_from(SecurityAlert).where(
            SecurityAlert.user_id == user.id, SecurityAlert.read_at.is_(None))) or 0,
    }


def _mfa_required(db: Session, user: User) -> bool:
    st = db.get(mailer.OfficeSettings, user.office_id)
    return bool(st and st.mfa_required)


@router.post("/change-password")
def change_password(body: ChangePasswordIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise DomainError("Senha atual incorreta.")
    try:
        validate_password_strength(body.new_password)
    except ValueError as e:
        raise DomainError(str(e))
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    # Encerra as demais sessões
    for s in db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None),
                                                  UserSession.id != request.state.session_id)):
        s.revoked_at = datetime.now(timezone.utc)
    audit(db, user, "senha.alterar", "user", user.id, ip=client_ip(request))
    alerts.raise_alert(db, user.office_id, "senha_alterada", f"A senha da conta {user.email} foi alterada.", user=user,
                       severity="INFO", ip=client_ip(request))
    db.commit()
    return {"ok": True}


@router.get("/sessions")
def sessions(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None),
                                                UserSession.expires_at > now).order_by(UserSession.last_seen_at.desc()))
    return [{"id": s.id, "criada_em": s.created_at, "ultimo_acesso": s.last_seen_at, "ip": s.ip, "navegador": s.user_agent,
             "atual": s.id == request.state.session_id} for s in rows]


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = db.get(UserSession, session_id)
    if s is None or s.user_id != user.id:
        raise HTTPException(404, "Sessão não encontrada.")
    s.revoked_at = datetime.now(timezone.utc)
    audit(db, user, "sessao.encerrar", "user_session", s.id, ip=client_ip(request))
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ MFA


def _check_password(user: User, password: str) -> None:
    if not verify_password(password, user.password_hash):
        raise DomainError("Senha incorreta.", status_code=403, code="senha_incorreta")


@router.get("/mfa")
def mfa_status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"ativo": user.mfa_secret is not None, "ativado_em": user.mfa_enabled_at,
            "codigos_restantes": mfa.remaining_recovery_codes(db, user) if user.mfa_secret else 0,
            "obrigatorio": _mfa_required(db, user)}


@router.post("/mfa/setup")
def mfa_setup(body: PasswordIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Gera um segredo novo (ainda não ativo). Ele só passa a valer depois de confirmado com um código do aplicativo."""
    _check_password(user, body.password)
    if user.mfa_secret:
        raise DomainError("A verificação em duas etapas já está ativa. Desative-a antes de cadastrar outro aparelho.")
    secret = mfa.new_secret()
    user.mfa_pending_secret = secret
    audit(db, user, "mfa.configurar", "user", user.id, ip=client_ip(request))
    db.commit()
    uri = mfa.otpauth_uri(secret, user.email)
    return {"segredo": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "uri": uri, "qr_svg": mfa.qr_svg(uri)}


@router.post("/mfa/enable")
def mfa_enable(body: CodeIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not user.mfa_pending_secret:
        raise DomainError("Comece a configuração novamente.")
    step = mfa.match(user.mfa_pending_secret, body.code)
    if step is None:
        raise DomainError("Código inválido. Confira se o horário do celular está automático e digite o código atual.")
    user.mfa_secret, user.mfa_pending_secret = user.mfa_pending_secret, None
    user.mfa_enabled_at = datetime.now(timezone.utc)
    user.mfa_last_step = step
    codes = mfa.new_recovery_codes(db, user)
    audit(db, user, "mfa.ativar", "user", user.id, ip=client_ip(request))
    db.commit()
    return {"ok": True, "codigos_recuperacao": codes}


@router.post("/mfa/disable")
def mfa_disable(body: PasswordCodeIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _check_password(user, body.password)
    if _mfa_required(db, user):
        raise DomainError("O escritório exige a verificação em duas etapas. Para trocar de aparelho, peça ao administrador "
                          "para redefini-la.")
    if not user.mfa_secret:
        return {"ok": True}
    if not (mfa.verify_user_code(user, body.code) or mfa.use_recovery_code(db, user, body.code)):
        raise DomainError("Código inválido.")
    mfa.disable(db, user)
    audit(db, user, "mfa.desativar", "user", user.id, ip=client_ip(request))
    alerts.raise_alert(db, user.office_id, "mfa_desativado", f"A verificação em duas etapas da conta {user.email} foi desativada.",
                       user=user, ip=client_ip(request))
    db.commit()
    return {"ok": True}


@router.post("/mfa/recovery-codes")
def mfa_recovery_codes(body: PasswordCodeIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _check_password(user, body.password)
    if not user.mfa_secret or not mfa.verify_user_code(user, body.code):
        raise DomainError("Código inválido.")
    codes = mfa.new_recovery_codes(db, user)
    audit(db, user, "mfa.novos_codigos", "user", user.id, ip=client_ip(request))
    db.commit()
    return {"codigos_recuperacao": codes}


# ------------------------------------------------------------------ recuperação de senha por e-mail


def _public_url(st) -> str:
    return ((st.public_url if st else None) or get_settings().public_url).rstrip("/")


@router.post("/forgot-password")
def forgot_password(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    """Envia o link de redefinição. A resposta é a mesma para e-mail cadastrado ou não (evita descobrir contas)."""
    generic = {"ok": True, "mensagem": "Se o e-mail estiver cadastrado, você receberá em instantes um link para criar uma nova "
                                       f"senha. O link vale por {RESET_MINUTES} minutos."}
    any_smtp = any(mailer.configured(st) for st in db.scalars(select(mailer.OfficeSettings)))
    if not any_smtp:
        raise DomainError("O envio de e-mail ainda não foi configurado neste sistema. Peça ao administrador do escritório para "
                          "redefinir sua senha em Usuários e permissões.", code="smtp_nao_configurado")
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if user is None or not user.is_active:
        return generic
    st = db.get(mailer.OfficeSettings, user.office_id)
    now = datetime.now(timezone.utc)
    recent = db.scalar(select(func.count()).select_from(PasswordReset).where(
        PasswordReset.user_id == user.id, PasswordReset.created_at >= now - timedelta(hours=1))) or 0
    if recent >= RESETS_PER_HOUR or not mailer.configured(st):
        audit(db, user, "senha.recuperar_ignorado", "user", user.id, ip=client_ip(request),
              after={"motivo": "limite" if recent >= RESETS_PER_HOUR else "smtp"})
        db.commit()
        return generic
    token = new_session_token()
    db.add(PasswordReset(user_id=user.id, token_hash=hash_token(token), expires_at=now + timedelta(minutes=RESET_MINUTES),
                         ip=client_ip(request)))
    link = f"{_public_url(st)}/redefinir-senha?token={token}"
    texto = (f"Olá, {user.name}.\n\nRecebemos um pedido para redefinir a senha da sua conta no Contábil Inteligente "
             f"({user.email}).\n\nPara criar uma nova senha, abra o link abaixo em até {RESET_MINUTES} minutos:\n{link}\n\n"
             "Se você não pediu, ignore este e-mail: sua senha continua a mesma.\n"
             f"Pedido feito do endereço IP {client_ip(request) or 'desconhecido'}.\n\nContábil Inteligente")
    try:
        mailer.send(st, user.email, "Redefinição de senha - Contábil Inteligente", texto)
    except DomainError as ex:
        # Resposta igual à de sucesso (não revela que a conta existe); os administradores recebem o aviso no sistema.
        audit(db, user, "senha.recuperar_falha_email", "user", user.id, ip=client_ip(request), after={"erro": ex.code})
        alerts.raise_alert(db, user.office_id, "email_falhou", f"O e-mail de redefinição de senha para {user.email} não pôde ser "
                           f"enviado: {ex.message} Confira a configuração do SMTP em Segurança e sistema.",
                           ip=client_ip(request), email_user=False)
        db.commit()
        return generic
    audit(db, user, "senha.recuperar_enviado", "user", user.id, ip=client_ip(request))
    db.commit()
    return generic


@router.post("/reset-password")
def reset_password(body: ResetIn, request: Request, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    pr = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == hash_token(body.token)))
    if pr is None or pr.used_at is not None or pr.expires_at < now:
        raise DomainError("Este link de redefinição é inválido ou já expirou. Peça um novo.", code="link_invalido")
    user = db.get(User, pr.user_id)
    if user is None or not user.is_active:
        raise DomainError("Este link de redefinição é inválido ou já expirou. Peça um novo.", code="link_invalido")
    try:
        validate_password_strength(body.new_password)
    except ValueError as e:
        raise DomainError(str(e))
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.failed_logins = 0
    user.locked_until = None
    for other in db.scalars(select(PasswordReset).where(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))):
        other.used_at = now
    for sess in db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))):
        sess.revoked_at = now
    audit(db, user, "senha.redefinir_email", "user", user.id, ip=client_ip(request))
    alerts.raise_alert(db, user.office_id, "senha_redefinida", f"A senha da conta {user.email} foi redefinida pelo link enviado "
                       "por e-mail. Todas as sessões abertas foram encerradas.", user=user, ip=client_ip(request))
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ alertas do próprio usuário


@router.get("/alerts")
def my_alerts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(SecurityAlert).where(SecurityAlert.user_id == user.id).order_by(SecurityAlert.id.desc()).limit(100))
    return [alerts.out(a) for a in rows]


@router.post("/alerts/read")
def read_alerts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    for a in db.scalars(select(SecurityAlert).where(SecurityAlert.user_id == user.id, SecurityAlert.read_at.is_(None))):
        a.read_at = now
    db.commit()
    return {"ok": True}
