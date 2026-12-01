"""Fiscal por empresa: NFS-e do Ambiente Nacional e Fator R do Simples Nacional."""
import datetime as dt
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.deps import CompanyCtx, require
from app.models import Certificate, NfseDocument
from app.services import certificates as certs
from app.services import fator_r as fr
from app.services import nfse as svc
from app.services.common import DomainError, audit

router = APIRouter(tags=["Fiscal"])
P = "/api/companies/{company_id}"


def _sync_out(ctx: CompanyCtx) -> dict:
    s = svc.sync_for(ctx.db, ctx.company)
    from app.services import esocial as es
    cid = s.certificate_id or es.config_for(ctx.db, ctx.company).certificate_id
    cert = ctx.db.get(Certificate, cid) if cid else None
    counts = dict(ctx.db.execute(select(NfseDocument.direcao, func.count()).where(NfseDocument.company_id == ctx.company_id)
                                 .group_by(NfseDocument.direcao)).all())
    return {"ambiente": s.environment, "ambiente_nome": svc.AMBIENTES[s.environment], "certificado_id": s.certificate_id,
            "certificado": {"id": cert.id, "nome": cert.label, "titular": cert.holder_name, "documento": cert.holder_doc,
                            "origem": cert.source.value, **certs.validity(cert)} if cert else None,
            "certificado_do_esocial": s.certificate_id is None and cert is not None,
            "ultimo_nsu": s.ult_nsu, "situacao": s.status, "mensagem": s.message, "ultima_busca": s.last_run_at,
            "proxima_busca_permitida": s.next_allowed_at, "historico": list(reversed((s.data or {}).get("log") or []))[:10],
            "eventos_aguardando_nota": sum(len(v) for v in ((s.data or {}).get("eventos_pendentes") or {}).values()),
            "contagem": counts}


@router.get(P + "/nfse/config")
def nfse_config(ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    out = _sync_out(ctx)
    ctx.db.commit()
    return out


@router.get(P + "/nfse/certificates")
def nfse_certificates(ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    """Certificados e-CNPJ ativos com a mesma raiz de CNPJ da empresa (exigência do Ambiente Nacional)."""
    rows = ctx.db.scalars(select(Certificate).where(Certificate.office_id == ctx.company.office_id, Certificate.active.is_(True),
                                                    (Certificate.company_id.is_(None)) | (Certificate.company_id == ctx.company_id))
                          .order_by(Certificate.not_after.desc()))
    return {"certificados": [{"id": c.id, "nome": c.label, "titular": c.holder_name, "documento": c.holder_doc,
                              "origem": c.source.value, "valido_ate": c.not_after, **certs.validity(c)}
                             for c in rows if not c.holder_doc or c.holder_doc[:8] == ctx.company.cnpj[:8]]}


class NfseConfigIn(BaseModel):
    environment: int = Field(ge=1, le=2)
    certificate_id: int | None = None


@router.put(P + "/nfse/config")
def nfse_set_config(body: NfseConfigIn, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    s = svc.sync_for(ctx.db, ctx.company)
    if body.certificate_id is not None:
        c = ctx.db.get(Certificate, body.certificate_id)
        if c is None or c.office_id != ctx.company.office_id or c.company_id not in (None, ctx.company_id) or not c.active:
            raise DomainError("Certificado não encontrado.", status_code=404)
    before = {"ambiente": s.environment, "certificado": s.certificate_id}
    if body.environment != s.environment:
        s.ult_nsu = 0  # cada ambiente tem sua própria sequência de NSU
        s.status, s.message, s.next_allowed_at = "NUNCA", None, None
    s.environment, s.certificate_id = body.environment, body.certificate_id
    audit(ctx.db, ctx.user, "nfse.configurar", "company", ctx.company_id, company_id=ctx.company_id, before=before,
          after={"ambiente": s.environment, "certificado": s.certificate_id})
    out = _sync_out(ctx)
    ctx.db.commit()
    return out


@router.post(P + "/nfse/sync")
def nfse_sync(ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    res = svc.synchronize(ctx.db, ctx.company, ctx.user)
    ctx.db.commit()
    return res


@router.post(P + "/nfse/files")
async def nfse_files(files: list[UploadFile] = File(...), ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    data, total = [], 0
    for f in files[:500]:
        b = await f.read(svc.MAX_ZIP + 1)
        total += len(b)
        if total > svc.MAX_ZIP:
            raise DomainError("Arquivos grandes demais: envie no máximo 50 MB por vez.")
        data.append((f.filename or "nota.xml", b))
    res = svc.read_files(ctx.db, ctx.company, ctx.user, data)
    ctx.db.commit()
    return res


def doc_out(d: NfseDocument) -> dict:
    return {"id": d.id, "chave": d.chave, "numero": d.numero, "emissao": d.emissao, "competencia": d.competencia,
            "direcao": d.direcao, "situacao": d.situacao, "valor_servicos": d.valor_servicos, "valor_liquido": d.valor_liquido,
            "valor_iss": d.valor_iss, "emitente": {"documento": d.emitente_doc, "nome": d.emitente_nome},
            "tomador": {"documento": d.tomador_doc, "nome": d.tomador_nome}, "descricao": d.descricao, "municipio": d.municipio,
            "origem": d.origem, "nsu": d.nsu, "eventos": d.eventos or []}


@router.get(P + "/nfse/documents")
def nfse_documents(start: dt.date, end: dt.date, direcao: str | None = None, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    stmt = select(NfseDocument).where(NfseDocument.company_id == ctx.company_id, NfseDocument.competencia >= start,
                                      NfseDocument.competencia <= end)
    if direcao:
        stmt = stmt.where(NfseDocument.direcao == direcao)
    rows = ctx.db.scalars(stmt.order_by(NfseDocument.competencia, NfseDocument.emissao, NfseDocument.id).limit(5000)).all()
    months: dict[str, dict] = {}
    for d in rows:
        if d.situacao != "NORMAL" or d.direcao == "TERCEIRO":
            continue
        m = months.setdefault(d.competencia.strftime("%Y-%m"), {"competencia": d.competencia.replace(day=1), "emitidas": Decimal(0),
                                                               "recebidas": Decimal(0), "qtd_emitidas": 0, "qtd_recebidas": 0,
                                                               "iss_emitidas": Decimal(0)})
        if d.direcao == "EMITIDA":
            m["emitidas"] += d.valor_servicos
            m["qtd_emitidas"] += 1
            m["iss_emitidas"] += d.valor_iss or 0
        else:
            m["recebidas"] += d.valor_servicos
            m["qtd_recebidas"] += 1
    return {"notas": [doc_out(d) for d in rows], "meses": [months[k] for k in sorted(months)]}


@router.get(P + "/nfse/documents/{doc_id}/xml")
def nfse_xml(doc_id: int, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    d = ctx.db.get(NfseDocument, doc_id)
    if d is None or d.company_id != ctx.company_id:
        raise DomainError("Nota não encontrada.", status_code=404)
    return Response(d.xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="NFSe-{d.chave}.xml"'})


# ------------------------------------------------------------------ Fator R

def _ym(v: str) -> dt.date:
    try:
        y, m = v.split("-")
        return dt.date(int(y), int(m), 1)
    except (ValueError, AttributeError):
        raise DomainError("Use o formato AAAA-MM.") from None


@router.get(P + "/fator-r")
def fator_r(pa: str | None = None, fonte: str | None = None, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    today = dt.date.today()
    return fr.calculate(ctx.db, ctx.company, _ym(pa) if pa else today.replace(day=1), fonte)


class MonthIn(BaseModel):
    folha: Decimal | None = Field(None, ge=0)
    receita: Decimal | None = Field(None, ge=0)
    observacao: str | None = Field(None, max_length=300)


@router.put(P + "/fator-r/months/{competencia}")
def fator_r_month(competencia: str, body: MonthIn, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    row = fr.set_month(ctx.db, ctx.company, ctx.user, _ym(competencia), body.folha, body.receita, body.observacao)
    ctx.db.commit()
    return {"competencia": _ym(competencia), "folha": row.payroll if row else None, "receita": row.revenue if row else None,
            "observacao": row.note if row else None}
