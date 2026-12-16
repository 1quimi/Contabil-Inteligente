"""NF-e e NFC-e de entrada e saída da empresa: importação de XML, busca na SEFAZ e manifestação do destinatário."""
import datetime as dt
import re

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.deps import CompanyCtx, require
from app.models import Certificate, NfeDocument
from app.services import certificates as certs
from app.services import nfe as svc
from app.services.common import DomainError, audit, only_digits

router = APIRouter(tags=["Fiscal"])
P = "/api/companies/{company_id}"
SITUACOES = {"AUTORIZADA": "Autorizada", "CANCELADA": "Cancelada", "DENEGADA": "Denegada", "SEM_PROTOCOLO": "Sem protocolo no arquivo"}
MANIF = {"CIENCIA": "Ciência da operação", "CONFIRMADA": "Operação confirmada", "DESCONHECIDA": "Operação desconhecida",
         "NAO_REALIZADA": "Operação não realizada"}


def _cert_out(c: Certificate | None) -> dict | None:
    if c is None:
        return None
    return {"id": c.id, "nome": c.label, "titular": c.holder_name, "documento": c.holder_doc, "origem": c.source.value,
            **certs.validity(c)}


def _config_out(ctx: CompanyCtx) -> dict:
    s = svc.sync_for(ctx.db, ctx.company)
    try:
        cert = svc._certificate(ctx.db, ctx.company, s)
        cert_erro = None
    except DomainError as ex:
        cert, cert_erro = None, ex.message
    counts = {f"{d}_{m}": n for d, m, n in ctx.db.execute(
        select(NfeDocument.direcao, NfeDocument.modelo, func.count()).where(NfeDocument.company_id == ctx.company_id)
        .group_by(NfeDocument.direcao, NfeDocument.modelo)).all()}
    usos = svc._uso_chave(s)
    return {"ambiente": s.environment, "ambiente_nome": svc.AMBIENTES[s.environment], "certificado_id": s.certificate_id,
            "certificado": _cert_out(cert), "certificado_erro": cert_erro, "ultimo_nsu": s.ult_nsu, "maior_nsu": s.max_nsu,
            "situacao": s.status, "mensagem": s.message, "ultima_busca": s.last_run_at, "proxima_busca_permitida": s.next_allowed_at,
            "historico": list(reversed((s.data or {}).get("log") or []))[:10],
            "eventos_aguardando_nota": sum(len(v) for v in ((s.data or {}).get("eventos_pendentes") or {}).values()),
            "consultas_chave_restantes": max(0, svc.MAX_CHAVE_HORA - len(usos)), "contagem": counts,
            "resumos_sem_manifestacao": svc.resumos_pendentes(ctx.db, ctx.company), "uf": ctx.company.uf}


@router.get(P + "/nfe/config")
def nfe_config(ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    out = _config_out(ctx)
    ctx.db.commit()
    return out


@router.get(P + "/nfe/certificates")
def nfe_certificates(ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    """e-CNPJ ativos com a mesma raiz de CNPJ da empresa (exigência da SEFAZ para a distribuição de DF-e)."""
    return {"certificados": [{**_cert_out(c), "valido_ate": c.not_after} for c in certs.usable_list(ctx.db, ctx.company)
                             if c.holder_doc and len(c.holder_doc) == 14 and c.holder_doc[:8] == ctx.company.cnpj[:8]]}


class NfeConfigIn(BaseModel):
    environment: int = Field(ge=1, le=2)
    certificate_id: int | None = None


@router.put(P + "/nfe/config")
def nfe_set_config(body: NfeConfigIn, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    s = svc.sync_for(ctx.db, ctx.company)
    if body.certificate_id is not None:
        c = ctx.db.get(Certificate, body.certificate_id)
        if not certs.usable_by(c, ctx.company) or not c.holder_doc or c.holder_doc[:8] != ctx.company.cnpj[:8]:
            raise DomainError("Escolha um e-CNPJ da própria empresa (mesma raiz de CNPJ).", status_code=404)
    before = {"ambiente": s.environment, "certificado": s.certificate_id}
    if body.environment != s.environment:
        s.ult_nsu, s.max_nsu = 0, 0  # cada ambiente tem sua própria sequência de NSU
        s.status, s.message, s.next_allowed_at = "NUNCA", None, None
    s.environment, s.certificate_id = body.environment, body.certificate_id
    audit(ctx.db, ctx.user, "nfe.configurar", "company", ctx.company_id, company_id=ctx.company_id, before=before,
          after={"ambiente": s.environment, "certificado": s.certificate_id})
    out = _config_out(ctx)
    ctx.db.commit()
    return out


@router.post(P + "/nfe/sync")
def nfe_sync(ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    res = svc.synchronize(ctx.db, ctx.company, ctx.user)
    ctx.db.commit()
    return res


class ChaveIn(BaseModel):
    chave: str = Field(min_length=44, max_length=60)


@router.post(P + "/nfe/fetch-key")
def nfe_fetch_key(body: ChaveIn, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    try:
        res = svc.fetch_by_key(ctx.db, ctx.company, ctx.user, body.chave)
    except DomainError:
        ctx.db.commit()  # guarda a consulta usada (limite de 20 por hora) e o bloqueio, se houver
        raise
    ctx.db.commit()
    return res


class ManifestIn(BaseModel):
    ids: list[int] = Field(default_factory=list, max_length=500)
    tipo: str
    justificativa: str | None = Field(default=None, max_length=255)
    todas_pendentes: bool = False


@router.post(P + "/nfe/manifest")
def nfe_manifest(body: ManifestIn, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    ids = body.ids
    if body.todas_pendentes:
        ids = list(ctx.db.scalars(select(NfeDocument.id).where(
            NfeDocument.company_id == ctx.company_id, NfeDocument.completo.is_(False), NfeDocument.manifestacao.is_(None),
            NfeDocument.situacao == "AUTORIZADA", NfeDocument.modelo == "55", NfeDocument.direcao == "ENTRADA")))
    res = svc.manifest(ctx.db, ctx.company, ctx.user, ids, body.tipo, body.justificativa)
    ctx.db.commit()
    return res


@router.post(P + "/nfe/files")
async def nfe_files(files: list[UploadFile] = File(...), ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    data, total = [], 0
    for f in files[:5000]:
        b = await f.read(svc.MAX_ZIP + 1)
        total += len(b)
        if total > svc.MAX_ZIP:
            raise DomainError("Arquivos grandes demais: envie no máximo 50 MB por vez (ou compacte em .zip).")
        data.append((f.filename or "nota.xml", b))
    res = svc.read_files(ctx.db, ctx.company, ctx.user, data)
    ctx.db.commit()
    return res


def doc_out(d: NfeDocument) -> dict:
    return {"id": d.id, "chave": d.chave, "modelo": d.modelo, "modelo_nome": svc.MODELOS.get(d.modelo, d.modelo),
            "direcao": d.direcao, "tp_nf": d.tp_nf, "origem": d.origem, "completo": d.completo, "numero": d.numero, "serie": d.serie,
            "emissao": d.emissao, "data": d.data_es, "natureza": d.natureza,
            "emitente": {"documento": d.emitente_doc, "nome": d.emitente_nome, "uf": d.emitente_uf},
            "destinatario": {"documento": d.destinatario_doc, "nome": d.destinatario_nome},
            "valor_total": d.valor_total, "valor_produtos": d.valor_produtos, "valor_desconto": d.valor_desconto,
            "valor_frete": d.valor_frete, "valor_icms": d.valor_icms, "valor_icms_st": d.valor_icms_st, "valor_ipi": d.valor_ipi,
            "valor_pis": d.valor_pis, "valor_cofins": d.valor_cofins, "cfops": d.cfops or [], "protocolo": d.protocolo,
            "situacao": d.situacao, "situacao_nome": SITUACOES.get(d.situacao, d.situacao), "manifestacao": d.manifestacao,
            "manifestacao_nome": MANIF.get(d.manifestacao or "", None), "eventos": d.eventos or [], "nsu": d.nsu}


@router.get(P + "/nfe/documents")
def nfe_documents(start: dt.date, end: dt.date, direcao: str = "ENTRADA", modelo: str | None = None, q: str | None = None,
                  ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    if direcao not in ("ENTRADA", "SAIDA", "TERCEIRO"):
        raise DomainError("Escolha entradas ou saídas.")
    stmt = select(NfeDocument).where(NfeDocument.company_id == ctx.company_id, NfeDocument.direcao == direcao,
                                     NfeDocument.data_es >= start, NfeDocument.data_es <= end)
    if modelo in ("55", "65"):
        stmt = stmt.where(NfeDocument.modelo == modelo)
    if q and q.strip():
        t = q.strip()
        dig = only_digits(t) if not re.search(r"[A-Za-zÀ-ÿ]", t) else ""
        conds = [NfeDocument.emitente_nome.ilike(f"%{t}%"), NfeDocument.destinatario_nome.ilike(f"%{t}%"),
                 NfeDocument.natureza.ilike(f"%{t}%")]
        if dig:
            conds += [NfeDocument.numero == (dig.lstrip("0") or "0"), NfeDocument.chave.contains(dig),
                      NfeDocument.emitente_doc.contains(dig), NfeDocument.destinatario_doc.contains(dig)]
        stmt = stmt.where(or_(*conds))
    rows = ctx.db.scalars(stmt.order_by(NfeDocument.data_es.desc(), NfeDocument.emissao.desc(), NfeDocument.id.desc()).limit(5000)).all()
    resumo = svc.period_summary(rows)
    return {"notas": [doc_out(d) for d in rows], "totais": resumo.get(direcao) or svc.period_summary([])["ENTRADA"],
            "limitado": len(rows) >= 5000}


def _get(ctx: CompanyCtx, doc_id: int) -> NfeDocument:
    d = ctx.db.get(NfeDocument, doc_id)
    if d is None or d.company_id != ctx.company_id:
        raise DomainError("Nota não encontrada.", status_code=404)
    return d


@router.get(P + "/nfe/documents/{doc_id}")
def nfe_document(doc_id: int, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    d = _get(ctx, doc_id)
    return {**doc_out(d), **svc.details(d)}


@router.get(P + "/nfe/documents/{doc_id}/xml")
def nfe_xml(doc_id: int, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    d = _get(ctx, doc_id)
    nome = ("NFCe" if d.modelo == "65" else "NFe") + d.chave + ("" if d.completo else "-resumo")
    return Response(d.xml, media_type="application/xml", headers={"Content-Disposition": f'attachment; filename="{nome}.xml"'})


@router.delete(P + "/nfe/documents/{doc_id}")
def nfe_delete(doc_id: int, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    """Tira do sistema uma nota importada por engano (não altera nada na SEFAZ)."""
    d = _get(ctx, doc_id)
    audit(ctx.db, ctx.user, "nfe.excluir", "nfe_document", d.id, company_id=ctx.company_id,
          before={"chave": d.chave, "direcao": d.direcao, "numero": d.numero, "valor": str(d.valor_total), "origem": d.origem})
    ctx.db.delete(d)
    ctx.db.commit()
    return {"ok": True}
