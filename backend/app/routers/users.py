from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import client_ip, require_office
from app.models import AuditLog, Company, CompanyAccess, Role, User, UserSession
from app.security import hash_password, validate_password_strength
from app.services.common import DomainError, audit, snapshot
from app.services.permissions import OFFICE_WIDE_ROLES, ROLE_LABELS, has_permission

router = APIRouter(prefix="/api", tags=["usuários e auditoria"])


class UserIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    role: Role
    temporary_password: str


class UserUpdate(BaseModel):
    name: str | None = None
    role: Role | None = None
    is_active: bool | None = None


class AccessIn(BaseModel):
    company_id: int
    role: Role


class ResetIn(BaseModel):
    temporary_password: str


def _out(db: Session, u: User) -> dict:
    acc = db.execute(select(CompanyAccess, Company).join(Company, Company.id == CompanyAccess.company_id)
                     .where(CompanyAccess.user_id == u.id)).all()
    return {"id": u.id, "nome": u.name, "email": u.email, "papel": u.role.value, "papel_nome": ROLE_LABELS[u.role],
            "ativo": u.is_active, "ultimo_login": u.last_login_at, "bloqueado_ate": u.locked_until,
            "mfa_ativo": u.mfa_secret is not None,
            "acessos": [{"company_id": c.id, "empresa": c.razao_social, "papel": a.role.value} for a, c in acc]}


def _get(db: Session, admin: User, user_id: int) -> User:
    u = db.get(User, user_id)
    if u is None or u.office_id != admin.office_id:
        raise HTTPException(404, "Usuário não encontrado.")
    return u


@router.get("/roles")
def roles():
    return [{"valor": r.value, "nome": ROLE_LABELS[r]} for r in Role]


@router.get("/users")
def list_users(admin: User = Depends(require_office("usuarios.gerenciar")), db: Session = Depends(get_db)):
    return [_out(db, u) for u in db.scalars(select(User).where(User.office_id == admin.office_id).order_by(User.name))]


@router.post("/users", status_code=201)
def create_user(body: UserIn, request: Request, admin: User = Depends(require_office("usuarios.gerenciar")), db: Session = Depends(get_db)):
    if body.role == Role.ADMIN and admin.role != Role.ADMIN:
        raise HTTPException(403, "Somente o administrador geral pode criar outro administrador.")
    if db.scalar(select(User.id).where(User.email == body.email.lower())):
        raise DomainError("Já existe usuário com este e-mail.", status_code=409)
    try:
        validate_password_strength(body.temporary_password)
    except ValueError as e:
        raise DomainError(str(e))
    u = User(office_id=admin.office_id, name=body.name.strip(), email=body.email.lower(), role=body.role, is_active=True,
             password_hash=hash_password(body.temporary_password), must_change_password=True)
    db.add(u)
    db.flush()
    audit(db, admin, "usuario.criar", "user", u.id, ip=client_ip(request), after=snapshot(u, ["name", "email", "role"]))
    db.commit()
    return _out(db, u)


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, request: Request, admin: User = Depends(require_office("usuarios.gerenciar")),
                db: Session = Depends(get_db)):
    u = _get(db, admin, user_id)
    before = snapshot(u, ["name", "role", "is_active"])
    if u.id == admin.id and (body.is_active is False or (body.role and body.role != u.role)):
        raise DomainError("Você não pode desativar ou alterar o próprio perfil.")
    if (body.role == Role.ADMIN or u.role == Role.ADMIN) and admin.role != Role.ADMIN:
        raise HTTPException(403, "Somente o administrador geral pode alterar administradores.")
    if body.name:
        u.name = body.name.strip()
    if body.role:
        u.role = body.role
    if body.is_active is not None:
        u.is_active = body.is_active
        if not body.is_active:
            for s in db.scalars(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None))):
                s.revoked_at = datetime.now(timezone.utc)
    audit(db, admin, "usuario.alterar", "user", u.id, ip=client_ip(request), before=before, after=snapshot(u, ["name", "role", "is_active"]))
    db.commit()
    return _out(db, u)


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: int, body: ResetIn, request: Request, admin: User = Depends(require_office("usuarios.gerenciar")),
                   db: Session = Depends(get_db)):
    u = _get(db, admin, user_id)
    try:
        validate_password_strength(body.temporary_password)
    except ValueError as e:
        raise DomainError(str(e))
    u.password_hash = hash_password(body.temporary_password)
    u.must_change_password = True
    u.locked_until = None
    u.failed_logins = 0
    for s in db.scalars(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None))):
        s.revoked_at = datetime.now(timezone.utc)
    audit(db, admin, "usuario.redefinir_senha", "user", u.id, ip=client_ip(request))
    db.commit()
    return {"ok": True}


@router.post("/users/{user_id}/reset-mfa")
def reset_mfa(user_id: int, request: Request, admin: User = Depends(require_office("usuarios.gerenciar")), db: Session = Depends(get_db)):
    """Para quem perdeu o celular e os códigos de recuperação: desativa o MFA e encerra as sessões do usuário."""
    from app.services import alerts, mfa
    u = _get(db, admin, user_id)
    if u.id == admin.id:
        raise DomainError("Use Minha conta para alterar a sua própria verificação em duas etapas.")
    mfa.disable(db, u)
    for s in db.scalars(select(UserSession).where(UserSession.user_id == u.id, UserSession.revoked_at.is_(None))):
        s.revoked_at = datetime.now(timezone.utc)
    audit(db, admin, "usuario.redefinir_mfa", "user", u.id, ip=client_ip(request))
    alerts.raise_alert(db, u.office_id, "mfa_redefinido", f"{admin.name} redefiniu a verificação em duas etapas da conta {u.email}. "
                       "Cadastre o aplicativo autenticador de novo no próximo acesso.", user=u, ip=client_ip(request))
    db.commit()
    return _out(db, u)


@router.put("/users/{user_id}/access")
def set_access(user_id: int, body: list[AccessIn], request: Request, admin: User = Depends(require_office("usuarios.gerenciar")),
               db: Session = Depends(get_db)):
    u = _get(db, admin, user_id)
    valid = set(db.scalars(select(Company.id).where(Company.office_id == admin.office_id)))
    if any(a.company_id not in valid for a in body):
        raise HTTPException(404, "Empresa não encontrada.")
    if any(a.role in (Role.ADMIN, Role.SOCIO) for a in body):
        raise DomainError("Administrador e sócio têm acesso a todas as empresas; use outro perfil por empresa.")
    before = [{"company_id": a.company_id, "role": a.role.value}
              for a in db.scalars(select(CompanyAccess).where(CompanyAccess.user_id == u.id))]
    for a in db.scalars(select(CompanyAccess).where(CompanyAccess.user_id == u.id)):
        db.delete(a)
    db.flush()
    for a in body:
        db.add(CompanyAccess(user_id=u.id, company_id=a.company_id, role=a.role))
    audit(db, admin, "usuario.acessos", "user", u.id, ip=client_ip(request), before={"acessos": before},
          after={"acessos": [{"company_id": a.company_id, "role": a.role.value} for a in body]})
    db.commit()
    return _out(db, u)


@router.get("/audit")
def audit_log(company_id: int | None = None, action: str | None = None, limit: int = 200, offset: int = 0,
              admin: User = Depends(require_office("auditoria.ver")), db: Session = Depends(get_db)):
    q = select(AuditLog, User.name).outerjoin(User, User.id == AuditLog.user_id).where(AuditLog.office_id == admin.office_id)
    if admin.role not in OFFICE_WIDE_ROLES:
        # Perfis sem visão do escritório só veem a auditoria das empresas em que têm a permissão.
        allowed = [a.company_id for a in db.scalars(select(CompanyAccess).where(CompanyAccess.user_id == admin.id))
                   if has_permission(a.role, "auditoria.ver")]
        q = q.where(AuditLog.company_id.in_(allowed or [0]))
    if company_id:
        q = q.where(AuditLog.company_id == company_id)
    if action:
        q = q.where(AuditLog.action.ilike(f"{action}%"))
    rows = db.execute(q.order_by(AuditLog.id.desc()).limit(min(limit, 1000)).offset(offset)).all()
    return [{"id": a.id, "data": a.created_at, "usuario": n, "acao": a.action, "entidade": a.entity, "entidade_id": a.entity_id,
             "empresa_id": a.company_id, "antes": a.before, "depois": a.after, "ip": a.ip} for a, n in rows]
