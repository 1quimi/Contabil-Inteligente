from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Path, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Company, CompanyAccess, OfficeSettings, Role, User, UserSession
from app.security import hash_token
from app.services.permissions import OFFICE_WIDE_ROLES, has_permission


TRUSTED_PROXIES = {"127.0.0.1", "::1"}


def client_ip(request: Request) -> str | None:
    """IP de quem acessou. Atrás das telas (Next.js, na mesma máquina), vale o X-Forwarded-For que ele repassa."""
    host = request.client.host if request.client else None
    fwd = request.headers.get("x-forwarded-for")
    if host in TRUSTED_PROXIES and fwd:
        return fwd.split(",")[0].strip()[:64] or host
    return host


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    s = get_settings()
    token = request.cookies.get(s.cookie_name)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:]
    if not token:
        raise HTTPException(401, "Sessão não encontrada. Faça login.")
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
    now = datetime.now(timezone.utc)
    if (sess is None or sess.revoked_at is not None or sess.expires_at < now
            or sess.last_seen_at < now - timedelta(minutes=s.session_idle_minutes)):
        raise HTTPException(401, "Sessão expirada. Faça login novamente.")
    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        raise HTTPException(401, "Usuário inativo.")
    if sess.last_seen_at < now - timedelta(minutes=1):
        sess.last_seen_at = now
        db.commit()
    request.state.session_id = sess.id
    if not user.mfa_secret and not request.url.path.startswith("/api/auth/"):
        st = db.get(OfficeSettings, user.office_id)
        if st is not None and st.mfa_required:
            from app.services.common import DomainError
            raise DomainError("O escritório exige a verificação em duas etapas. Ative-a em Minha conta para continuar.",
                              status_code=403, code="mfa_obrigatorio")
    return user


def company_role(db: Session, user: User, company: Company) -> Role | None:
    if company.office_id != user.office_id:
        return None
    if user.role in OFFICE_WIDE_ROLES:
        return user.role
    acc = db.scalar(select(CompanyAccess).where(CompanyAccess.user_id == user.id, CompanyAccess.company_id == company.id))
    return acc.role if acc else None


@dataclass
class CompanyCtx:
    user: User
    company: Company
    role: Role
    db: Session

    @property
    def company_id(self) -> int:
        return self.company.id


def require(perm: str):
    """Dependência: usuário autenticado com a permissão `perm` na empresa da rota."""

    def dep(company_id: int = Path(...), user: User = Depends(current_user), db: Session = Depends(get_db)) -> CompanyCtx:
        company = db.get(Company, company_id)
        role = company_role(db, user, company) if company else None
        if company is None or role is None:
            # Mesma resposta para inexistente e sem acesso: evita enumeração entre clientes.
            raise HTTPException(404, "Empresa não encontrada.")
        if not has_permission(role, perm):
            raise HTTPException(403, "Você não tem permissão para esta operação nesta empresa.")
        return CompanyCtx(user=user, company=company, role=role, db=db)

    return dep


def require_office(perm: str):
    def dep(user: User = Depends(current_user)) -> User:
        if not has_permission(user.role, perm):
            raise HTTPException(403, "Você não tem permissão para esta operação.")
        return user

    return dep
