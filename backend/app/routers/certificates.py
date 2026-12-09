"""Central de certificados digitais A1 do escritório e das empresas.

A senha e o arquivo do certificado nunca voltam ao navegador. Certificados do Windows ficam no repositório do Windows;
aqui só se guarda a impressão digital e os dados públicos.
"""
import base64

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import require_office
from app.models import Certificate, CertificateUse, CertSource, Company, User
from app.services import certificates as svc
from app.services.common import DomainError, audit

router = APIRouter(prefix="/api/certificates", tags=["certificados"])
PERM = "certificados.gerenciar"


def cert_out(db: Session, c: Certificate) -> dict:
    comp = db.get(Company, c.company_id) if c.company_id else None
    return {"id": c.id, "origem": c.source.value, "nome": c.label, "titular": c.holder_name, "documento": c.holder_doc,
            "emissor": c.issuer, "serie": c.serial, "impressao_digital": c.thumbprint, "valido_de": c.not_before,
            "valido_ate": c.not_after, "ativo": c.active,
            "empresa": {"id": comp.id, "razao_social": comp.razao_social} if comp else None, **svc.validity(c)}


def _company(db: Session, user: User, company_id: int | None) -> Company | None:
    if company_id is None:
        return None
    comp = db.get(Company, company_id)
    if comp is None or comp.office_id != user.office_id:
        raise DomainError("Empresa não encontrada.", status_code=404)
    return comp


def _get(db: Session, user: User, cert_id: int) -> Certificate:
    c = db.get(Certificate, cert_id)
    if c is None or c.office_id != user.office_id:
        raise DomainError("Certificado não encontrado.", status_code=404)
    return c


def _duplicate(db: Session, user: User, thumbprint: str) -> None:
    if db.scalar(select(Certificate.id).where(Certificate.office_id == user.office_id, Certificate.thumbprint == thumbprint,
                                              Certificate.active.is_(True))):
        raise DomainError("Este certificado já está cadastrado.", status_code=409)


@router.get("")
def list_certificates(user: User = Depends(require_office(PERM)), db: Session = Depends(get_db)):
    rows = db.scalars(select(Certificate).where(Certificate.office_id == user.office_id)
                      .order_by(Certificate.active.desc(), Certificate.not_after))
    return {"certificados": [cert_out(db, c) for c in rows], "windows_disponivel": svc.windows_available()}


@router.post("/pfx", status_code=201)
async def upload_pfx(file: UploadFile = File(...), password: str = Form(""), label: str = Form(..., min_length=2, max_length=120),
                     company_id: int | None = Form(None), user: User = Depends(require_office(PERM)),
                     db: Session = Depends(get_db)):
    limit = get_settings().pfx_max_bytes
    data = await file.read(limit + 1)
    if not data:
        raise DomainError("Arquivo vazio.")
    if len(data) > limit:
        raise DomainError("Arquivo grande demais para um certificado A1.")
    comp = _company(db, user, company_id)
    _key, cert, _chain = svc.load_pfx(data, password)
    d = svc.describe(cert)
    _duplicate(db, user, d["thumbprint"])
    comp = svc.owner_company(db, user.office_id, d.get("holder_doc"), comp)
    c = Certificate(office_id=user.office_id, company_id=comp.id if comp else None, source=CertSource.PFX, label=label.strip(),
                    pfx=base64.b64encode(data).decode(), password=password or None, active=True, created_by=user.id, **d)
    db.add(c)
    db.flush()
    svc.log_use(db, c, user, "cadastro", "arquivo .pfx", company_id=c.company_id)
    audit(db, user, "certificado.cadastrar", "certificate", c.id, company_id=c.company_id,
          after={"origem": "PFX", "titular": c.holder_name, "validade": c.not_after.isoformat()})
    db.commit()
    return cert_out(db, c)


@router.get("/windows")
def windows_certificates(user: User = Depends(require_office(PERM)), db: Session = Depends(get_db)):
    """Certificados do repositório Pessoal do Windows (os mesmos que o Chrome e o Edge usam)."""
    items = svc.list_windows_certificates()
    known = set(db.scalars(select(Certificate.thumbprint).where(Certificate.office_id == user.office_id,
                                                                 Certificate.active.is_(True))))
    for it in items:
        it["cadastrado"] = it["thumbprint"] in known
    return {"certificados": items}


class WindowsIn(BaseModel):
    thumbprint: str = Field(pattern=r"^[0-9A-Fa-f]{40}$")
    label: str = Field(min_length=2, max_length=120)
    company_id: int | None = None


@router.post("/windows", status_code=201)
def register_windows(body: WindowsIn, user: User = Depends(require_office(PERM)), db: Session = Depends(get_db)):
    comp = _company(db, user, body.company_id)
    tp = body.thumbprint.upper()
    found = next((d for d in svc.list_windows_certificates() if d["thumbprint"] == tp), None)
    if found is None:
        raise DomainError("Certificado não encontrado no Windows deste computador.", status_code=404)
    if not found["tem_chave"]:
        raise DomainError("O Windows não tem a chave privada deste certificado (reinstale o A1 com a chave).")
    _duplicate(db, user, tp)
    d = {k: found[k] for k in ("subject", "holder_name", "holder_doc", "issuer", "serial", "thumbprint", "not_before", "not_after")}
    comp = svc.owner_company(db, user.office_id, d.get("holder_doc"), comp)
    c = Certificate(office_id=user.office_id, company_id=comp.id if comp else None, source=CertSource.WINDOWS,
                    label=body.label.strip(), active=True, created_by=user.id, **d)
    db.add(c)
    db.flush()
    svc.log_use(db, c, user, "cadastro", "certificado do Windows", company_id=c.company_id)
    audit(db, user, "certificado.cadastrar", "certificate", c.id, company_id=c.company_id,
          after={"origem": "WINDOWS", "titular": c.holder_name, "validade": c.not_after.isoformat()})
    db.commit()
    return cert_out(db, c)


@router.post("/{cert_id}/deactivate")
def deactivate(cert_id: int, user: User = Depends(require_office(PERM)), db: Session = Depends(get_db)):
    """Desativa o certificado e descarta o arquivo e a senha guardados (o histórico de uso permanece)."""
    c = _get(db, user, cert_id)
    if not c.active:
        raise DomainError("Certificado já desativado.")
    c.active, c.pfx, c.password = False, None, None
    svc.log_use(db, c, user, "desativacao", company_id=c.company_id)
    audit(db, user, "certificado.desativar", "certificate", c.id, company_id=c.company_id)
    db.commit()
    return cert_out(db, c)


@router.get("/{cert_id}/uses")
def uses(cert_id: int, user: User = Depends(require_office(PERM)), db: Session = Depends(get_db)):
    c = _get(db, user, cert_id)
    rows = db.scalars(select(CertificateUse).where(CertificateUse.certificate_id == c.id)
                      .order_by(CertificateUse.id.desc()).limit(200))
    users = {u.id: u.name for u in db.scalars(select(User).where(User.office_id == user.office_id))}
    return {"usos": [{"data": u.created_at, "acao": u.action, "detalhe": u.detail, "sucesso": u.success,
                      "usuario": users.get(u.user_id), "empresa_id": u.company_id} for u in rows]}


@router.get("/alerts")
def alerts(user: User = Depends(require_office(PERM)), db: Session = Depends(get_db)):
    """Certificados ativos vencidos ou que vencem em até 30 dias."""
    rows = db.scalars(select(Certificate).where(Certificate.office_id == user.office_id, Certificate.active.is_(True)))
    return {"alertas": [cert_out(db, c) for c in rows if svc.validity(c)["alerta"] != "green"]}
