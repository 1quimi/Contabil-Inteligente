from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import client_ip, company_role, current_user
from app.models import Company, Office, Role, User, UserSession
from app.security import hash_password, hash_token, new_session_token, validate_password_strength, verify_password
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


def _start_session(db: Session, user: User, request: Request, response: Response) -> None:
    s = get_settings()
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


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    s = get_settings()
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
        user.failed_logins += 1
        if user.failed_logins >= s.max_failed_logins:
            user.locked_until = now + timedelta(minutes=s.lockout_minutes)
            user.failed_logins = 0
            audit(db, user, "login.bloqueio_aplicado", "user", user.id, ip=client_ip(request))
        else:
            audit(db, user, "login.falha", "user", user.id, ip=client_ip(request))
        db.commit()
        raise generic
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    _start_session(db, user, request, response)
    audit(db, user, "login.sucesso", "user", user.id, ip=client_ip(request))
    db.commit()
    return {"ok": True, "must_change_password": user.must_change_password}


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
    }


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
