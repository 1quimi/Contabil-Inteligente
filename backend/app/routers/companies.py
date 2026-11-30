from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import CompanyCtx, client_ip, current_user, require
from app.models import Company, TaxRegime, User
from app.services.chart_template import install_default_chart
from app.services.common import DomainError, audit, only_digits, snapshot, valid_cnpj, valid_cpf
from app.services.permissions import has_permission

router = APIRouter(prefix="/api/companies", tags=["empresas"])

UFS = {"AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN",
       "RS", "RO", "RR", "SC", "SP", "SE", "TO"}


class CompanyIn(BaseModel):
    razao_social: str = Field(min_length=2, max_length=200)
    nome_fantasia: str | None = None
    cnpj: str
    inscricao_estadual: str | None = None
    inscricao_municipal: str | None = None
    cnae_principal: str | None = None
    cnaes_secundarios: list[str] = []
    logradouro: str | None = None
    numero: str | None = None
    complemento: str | None = None
    bairro: str | None = None
    municipio: str | None = None
    codigo_municipio_ibge: str | None = None
    uf: str | None = None
    cep: str | None = None
    regime_tributario: TaxRegime
    natureza_juridica: str | None = None
    data_abertura: date | None = None
    responsavel_nome: str | None = None
    responsavel_cpf: str | None = None
    contador_nome: str | None = None
    contador_crc: str | None = None
    contador_cpf: str | None = None
    auto_post_high_confidence: bool = True

    @field_validator("cnpj")
    @classmethod
    def _cnpj(cls, v):
        d = only_digits(v)
        if not valid_cnpj(d):
            raise ValueError("CNPJ inválido.")
        return d

    @field_validator("responsavel_cpf", "contador_cpf")
    @classmethod
    def _cpf(cls, v):
        if not v:
            return None
        d = only_digits(v)
        if not valid_cpf(d):
            raise ValueError("CPF inválido.")
        return d

    @field_validator("cnae_principal")
    @classmethod
    def _cnae(cls, v):
        if not v:
            return None
        d = only_digits(v)
        if len(d) != 7:
            raise ValueError("CNAE deve ter 7 dígitos.")
        return d

    @field_validator("cnaes_secundarios")
    @classmethod
    def _cnaes(cls, v):
        out = []
        for x in v or []:
            d = only_digits(x)
            if len(d) != 7:
                raise ValueError(f"CNAE secundário inválido: {x}")
            out.append(d)
        return out

    @field_validator("cep")
    @classmethod
    def _cep(cls, v):
        if not v:
            return None
        d = only_digits(v)
        if len(d) != 8:
            raise ValueError("CEP deve ter 8 dígitos.")
        return d

    @field_validator("uf")
    @classmethod
    def _uf(cls, v):
        if not v:
            return None
        if v.upper() not in UFS:
            raise ValueError("UF inválida.")
        return v.upper()

    @field_validator("natureza_juridica")
    @classmethod
    def _nj(cls, v):
        if not v:
            return None
        d = only_digits(v)
        if len(d) != 4:
            raise ValueError("Natureza jurídica deve ter 4 dígitos (ex.: 206-2).")
        return d


class CompanyCreate(CompanyIn):
    instalar_plano_padrao: bool = True


def _out(c: Company, role=None) -> dict:
    d = {k: getattr(c, k) for k in CompanyIn.model_fields}
    d["id"] = c.id
    d["regime_tributario"] = c.regime_tributario.value
    if role is not None:
        d["papel"] = role.value
    # CPFs são exibidos mascarados; o valor completo fica criptografado no servidor.
    for k in ("responsavel_cpf", "contador_cpf"):
        v = d.get(k)
        d[k] = f"***.{v[3:6]}.{v[6:9]}-**" if v else None
    return d


@router.get("")
def list_companies(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.deps import company_role
    out = []
    for c in db.scalars(select(Company).where(Company.office_id == user.office_id).order_by(Company.razao_social)):
        r = company_role(db, user, c)
        if r:
            out.append(_out(c, r))
    return out


@router.post("", status_code=201)
def create_company(body: CompanyCreate, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not has_permission(user.role, "empresa.editar") or user.role.value not in ("ADMIN", "SOCIO", "CONTADOR"):
        raise HTTPException(403, "Você não tem permissão para cadastrar empresas.")
    if db.scalar(select(Company.id).where(Company.office_id == user.office_id, Company.cnpj == body.cnpj)):
        raise DomainError("Já existe empresa com este CNPJ no escritório.", status_code=409)
    data = body.model_dump(exclude={"instalar_plano_padrao"})
    c = Company(office_id=user.office_id, is_active=True, **data)
    db.add(c)
    db.flush()
    if user.role.value == "CONTADOR":
        from app.models import CompanyAccess
        db.add(CompanyAccess(user_id=user.id, company_id=c.id, role=user.role))
    n = install_default_chart(db, c.id) if body.instalar_plano_padrao else 0
    audit(db, user, "empresa.criar", "company", c.id, company_id=c.id, ip=client_ip(request),
          after={**snapshot(c), "plano_padrao_contas": n})
    db.commit()
    return _out(c)


@router.get("/{company_id}")
def get_company(ctx: CompanyCtx = Depends(require("empresa.ver"))):
    return _out(ctx.company, ctx.role)


@router.put("/{company_id}")
def update_company(body: CompanyIn, request: Request, ctx: CompanyCtx = Depends(require("empresa.editar"))):
    db, c = ctx.db, ctx.company
    if body.cnpj != c.cnpj and db.scalar(select(Company.id).where(Company.office_id == c.office_id, Company.cnpj == body.cnpj)):
        raise DomainError("Já existe empresa com este CNPJ no escritório.", status_code=409)
    before = snapshot(c)
    data = body.model_dump()
    # CPF não reenviado (campo mascarado) mantém o valor atual
    for k in ("responsavel_cpf", "contador_cpf"):
        if data.get(k) is None:
            data.pop(k)
    for k, v in data.items():
        setattr(c, k, v)
    audit(db, ctx.user, "empresa.alterar", "company", c.id, company_id=c.id, ip=client_ip(request), before=before, after=snapshot(c))
    db.commit()
    return _out(c, ctx.role)
