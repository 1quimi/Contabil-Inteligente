"""Fiscal por empresa: NFS-e do Ambiente Nacional e Fator R do Simples Nacional."""
import datetime as dt
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.deps import CompanyCtx, require
from app.models import Account, Certificate, NfseDocument, NfseEmission
from app.services import auto_settle
from app.services import certificates as certs
from app.services import fator_r as fr
from app.services import nfse_contabil as contab
from app.services import nfse as svc
from app.services import nfse_emissao as emi
from app.services.common import DomainError, audit, only_digits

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
            "contagem": counts,
            "contab_pendentes": ctx.db.scalar(select(func.count()).select_from(NfseDocument).where(
                NfseDocument.company_id == ctx.company_id, NfseDocument.contab_status.in_(("PENDENTE", "ERRO"))))}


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
    auto_settle.run(ctx.db, ctx.company_id, ctx.user)  # títulos novos x extrato já importado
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
    auto_settle.run(ctx.db, ctx.company_id, ctx.user)  # títulos novos x extrato já importado
    ctx.db.commit()
    return res


def doc_out(d: NfseDocument) -> dict:
    return {"id": d.id, "chave": d.chave, "numero": d.numero, "emissao": d.emissao, "competencia": d.competencia,
            "direcao": d.direcao, "situacao": d.situacao, "valor_servicos": d.valor_servicos, "valor_liquido": d.valor_liquido,
            "valor_iss": d.valor_iss, "emitente": {"documento": d.emitente_doc, "nome": d.emitente_nome},
            "tomador": {"documento": d.tomador_doc, "nome": d.tomador_nome}, "descricao": d.descricao, "municipio": d.municipio,
            "origem": d.origem, "nsu": d.nsu, "eventos": d.eventos or [],
            "contabil": {"situacao": d.contab_status, "situacao_nome": contab.STATUS.get(d.contab_status, d.contab_status),
                         "mensagem": d.contab_message, "lancamento_id": d.entry_id, "titulo_id": d.title_id}}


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


def _accounting_out(ctx: CompanyCtx) -> dict:
    cfg = contab.settings(ctx.db, ctx.company)
    accs = {a.id: a for a in ctx.db.scalars(select(Account).where(Account.id.in_([v for v in cfg["contas"].values() if v])))}
    counts = dict(ctx.db.execute(select(NfseDocument.contab_status, func.count()).where(
        NfseDocument.company_id == ctx.company_id).group_by(NfseDocument.contab_status)).all())
    return {"contas": [{"funcao": k, "rotulo": rot, "conta_id": cfg["contas"][k],
                        "conta": f"{accs[cfg['contas'][k]].code} - {accs[cfg['contas'][k]].name}" if cfg["contas"][k] else None}
                       for k, (rot, _, _) in contab.CONTAS.items()],
            "prazo_receber": cfg["prazo_receber"], "prazo_pagar": cfg["prazo_pagar"], "contagem": counts,
            "situacoes": contab.STATUS}


@router.get(P + "/nfse/accounting")
def nfse_accounting(ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    out = _accounting_out(ctx)
    ctx.db.commit()
    return out


class AccountingIn(BaseModel):
    contas: dict[str, int | None]
    prazo_receber: int = Field(30, ge=0, le=365)
    prazo_pagar: int = Field(30, ge=0, le=365)


@router.put(P + "/nfse/accounting")
def nfse_set_accounting(body: AccountingIn, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    contab.save_settings(ctx.db, ctx.company, ctx.user, body.contas, body.prazo_receber, body.prazo_pagar)
    out = _accounting_out(ctx)
    ctx.db.commit()
    return out


class PostIn(BaseModel):
    start: dt.date | None = None
    end: dt.date | None = None
    ids: list[int] | None = None
    relancar_estornadas: bool = False


@router.post(P + "/nfse/accounting/post")
def nfse_post_pending(body: PostIn, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    res = contab.post_pending(ctx.db, ctx.company, ctx.user, body.start, body.end, body.ids, body.relancar_estornadas)
    auto_settle.run(ctx.db, ctx.company_id, ctx.user)  # títulos novos x extrato já importado
    ctx.db.commit()
    return res


class IgnoreIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=300)


@router.post(P + "/nfse/documents/{doc_id}/ignore")
def nfse_ignore(doc_id: int, body: IgnoreIn, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    d = ctx.db.get(NfseDocument, doc_id)
    if d is None or d.company_id != ctx.company_id:
        raise DomainError("Nota não encontrada.", status_code=404)
    contab.ignore(ctx.db, ctx.company, ctx.user, d, body.motivo)
    ctx.db.commit()
    return doc_out(d)


@router.post(P + "/nfse/documents/{doc_id}/reimport")
def nfse_reimport(doc_id: int, ctx: CompanyCtx = Depends(require("fiscal.editar"))):
    d = ctx.db.get(NfseDocument, doc_id)
    if d is None or d.company_id != ctx.company_id:
        raise DomainError("Nota não encontrada.", status_code=404)
    contab.reimport(ctx.db, ctx.company, ctx.user, d)
    auto_settle.run(ctx.db, ctx.company_id, ctx.user)  # títulos novos x extrato já importado
    ctx.db.commit()
    return doc_out(d)


@router.get(P + "/nfse/documents/{doc_id}/xml")
def nfse_xml(doc_id: int, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    d = ctx.db.get(NfseDocument, doc_id)
    if d is None or d.company_id != ctx.company_id:
        raise DomainError("Nota não encontrada.", status_code=404)
    return Response(d.xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="NFSe-{d.chave}.xml"'})


@router.get(P + "/nfse/documents/{doc_id}/pdf")
def nfse_pdf(doc_id: int, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    """DANFSe oficial (PDF) baixado do Ambiente Nacional com o certificado da empresa."""
    d = ctx.db.get(NfseDocument, doc_id)
    if d is None or d.company_id != ctx.company_id:
        raise DomainError("Nota não encontrada.", status_code=404)
    pdf, origem = svc.danfse_pdf(ctx.db, ctx.company, ctx.user, d)
    ctx.db.commit()
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="NFSe-{d.numero or ""}-{d.chave}.pdf"',
                             "X-DANFSe-Origem": origem})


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


# ------------------------------------------------------------------ emissão de NFS-e (SEFIN Nacional)

def _emit_cfg_out(ctx: CompanyCtx) -> dict:
    c = emi.config_for(ctx.db, ctx.company)
    co = ctx.company
    cert = emi.certificate(ctx.db, ctx.company, c)
    return {"ambiente": c.environment, "ambiente_nome": emi.AMBIENTES[c.environment], "certificado_id": c.certificate_id,
            "certificado": {"id": cert.id, "nome": cert.label, "titular": cert.holder_name, **certs.validity(cert)} if cert else None,
            "versao": c.versao, "serie": c.serie, "proximo_numero": c.next_number, "op_simp_nac": c.op_simp_nac,
            "reg_ap_trib_sn": c.reg_ap_trib_sn, "reg_esp_trib": c.reg_esp_trib, "c_trib_nac": c.c_trib_nac,
            "c_trib_mun": c.c_trib_mun, "c_nbs": c.c_nbs, "descricao": c.descricao, "aliquota": c.aliquota,
            "p_tot_trib_sn": (c.data or {}).get("p_tot_trib_sn"),
            "municipio": ctx.company.codigo_municipio_ibge, "inscricao_municipal": ctx.company.inscricao_municipal,
            "pendencias": emi.problems(ctx.db, ctx.company, c),
            "ultima_nota": emi.last_number(ctx.db, ctx.company),
            "servicos_usados": emi.services_used(ctx.db, ctx.company),
            "prestador": {"razao_social": co.razao_social, "nome_fantasia": co.nome_fantasia, "cnpj": co.cnpj,
                          "inscricao_municipal": co.inscricao_municipal, "logradouro": co.logradouro, "numero": co.numero,
                          "complemento": co.complemento, "bairro": co.bairro, "municipio": co.municipio, "uf": co.uf,
                          "cep": co.cep},
            "opcoes": {"op_simp_nac": emi.OP_SIMP_NAC, "reg_esp_trib": emi.REG_ESP_TRIB, "reg_ap_trib_sn": emi.REG_AP_TRIB_SN,
                       "motivos_cancelamento": emi.MOTIVOS_CANCELAMENTO, "trib_issqn": emi.TRIB_ISSQN,
                       "tp_imunidade": emi.TP_IMUNIDADE, "tp_ret_issqn": emi.TP_RET_ISSQN, "cst_pis_cofins": emi.CST_PIS_COFINS,
                       "tp_ret_pis_cofins": emi.TP_RET_PIS_COFINS}}


@router.get(P + "/nfse/emit-config")
def emit_config(ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    out = _emit_cfg_out(ctx)
    ctx.db.commit()
    return out


class EmitConfigIn(BaseModel):
    environment: int = Field(ge=1, le=2)
    certificate_id: int | None = None
    serie: str = Field(pattern=r"^\d{1,5}$")
    proximo_numero: int = Field(ge=1, le=999999999999999)
    op_simp_nac: str = Field(pattern=r"^[123]$")
    reg_ap_trib_sn: str | None = Field(None, pattern=r"^[123]$")
    reg_esp_trib: str = Field("0", pattern=r"^[0-69]$")
    c_trib_nac: str = Field(pattern=r"^\d{6}$")
    c_trib_mun: str | None = Field(None, pattern=r"^\d{3}$")
    c_nbs: str | None = Field(None, pattern=r"^\d{9}$")
    descricao: str | None = Field(None, max_length=2000)
    aliquota: Decimal | None = Field(None, ge=0, le=Decimal("9.99"))
    p_tot_trib_sn: Decimal | None = Field(None, ge=0, le=100)
    confirm_production: bool = False


@router.post(P + "/nfse/emit-config/from-xml")
async def emit_config_from_xml(file: UploadFile | None = File(None), ctx: CompanyCtx = Depends(require("fiscal.emitir"))):
    """Lê uma NFS-e emitida pela empresa (arquivo enviado ou a última importada) e devolve os dados para a configuração."""
    if file is not None:
        b = await file.read(2 * 1024 * 1024 + 1)
        if len(b) > 2 * 1024 * 1024:
            raise DomainError("Arquivo grande demais para uma nota (máximo 2 MB).")
        try:
            xml = b.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise DomainError("O arquivo não está em UTF-8.") from None
    else:
        xml = contab.latest_emitted_xml(ctx.db, ctx.company)
    return contab.emitter_settings_from_xml(ctx.db, ctx.company, xml)


@router.put(P + "/nfse/emit-config")
def set_emit_config(body: EmitConfigIn, ctx: CompanyCtx = Depends(require("fiscal.emitir"))):
    c = emi.config_for(ctx.db, ctx.company)
    if body.environment == 1 and c.environment != 1 and not body.confirm_production:
        raise DomainError("Para emitir em produção, confirme que as notas terão validade jurídica.")
    if body.certificate_id is not None:
        cert = ctx.db.get(Certificate, body.certificate_id)
        if cert is None or cert.office_id != ctx.company.office_id or cert.company_id not in (None, ctx.company_id) or not cert.active:
            raise DomainError("Certificado não encontrado.", status_code=404)
    taken = ctx.db.scalar(select(func.max(NfseEmission.numero)).where(
        NfseEmission.company_id == ctx.company_id, NfseEmission.environment == body.environment,
        NfseEmission.serie == body.serie))
    if taken and body.proximo_numero <= taken:
        raise DomainError(f"O número {body.proximo_numero} já foi usado nesta série; o próximo livre é {taken + 1}.")
    before = {"ambiente": c.environment, "serie": c.serie, "numero": c.next_number}
    c.environment, c.certificate_id, c.serie, c.next_number = body.environment, body.certificate_id, body.serie, body.proximo_numero
    c.op_simp_nac, c.reg_esp_trib = body.op_simp_nac, body.reg_esp_trib
    c.reg_ap_trib_sn = body.reg_ap_trib_sn if body.op_simp_nac == "3" else None
    c.c_trib_nac, c.c_trib_mun, c.c_nbs = body.c_trib_nac, body.c_trib_mun, body.c_nbs
    c.descricao, c.aliquota = (body.descricao or "").strip() or None, body.aliquota
    c.data = {**(c.data or {}), "p_tot_trib_sn": str(body.p_tot_trib_sn) if body.p_tot_trib_sn is not None else None}
    c.updated_by = ctx.user.id
    audit(ctx.db, ctx.user, "nfse.configurar_emissao", "company", ctx.company_id, company_id=ctx.company_id, before=before,
          after={"ambiente": c.environment, "serie": c.serie, "numero": c.next_number})
    out = _emit_cfg_out(ctx)
    ctx.db.commit()
    return out


def emission_out(e: NfseEmission) -> dict:
    return {"id": e.id, "ambiente": e.environment, "serie": e.serie, "numero": e.numero, "dps_id": e.dps_id, "situacao": e.status,
            "competencia": e.competencia, "valor": e.valor, "tomador_documento": e.tomador_doc, "tomador": e.tomador_nome,
            "descricao": e.descricao, "chave": e.chave, "nfse_id": e.nfse_document_id, "mensagens": e.messages or [],
            "criado_em": e.created_at, "atualizado_em": e.updated_at}


@router.get(P + "/nfse/emissions")
def list_emissions(ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    rows = ctx.db.scalars(select(NfseEmission).where(NfseEmission.company_id == ctx.company_id).order_by(NfseEmission.id.desc()).limit(500))
    return {"emissoes": [emission_out(e) for e in rows]}


class EnderecoIn(BaseModel):
    logradouro: str = Field(min_length=1, max_length=255)
    numero: str | None = Field(None, max_length=60)
    complemento: str | None = Field(None, max_length=156)
    bairro: str | None = Field(None, max_length=60)
    cep: str
    cod_municipio: str = Field(pattern=r"^\d{7}$")


class TomadorIn(BaseModel):
    documento: str
    nome: str = Field(min_length=1, max_length=300)
    inscricao_municipal: str | None = Field(None, max_length=15)
    email: str | None = Field(None, max_length=80)
    telefone: str | None = Field(None, max_length=20)
    endereco: EnderecoIn | None = None



class PisCofinsIn(BaseModel):
    cst: str = Field(pattern=r"^\d{2}$")
    base: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    aliq_pis: Decimal | None = Field(None, ge=0, le=Decimal("99.99"), decimal_places=2)
    aliq_cofins: Decimal | None = Field(None, ge=0, le=Decimal("99.99"), decimal_places=2)
    v_pis: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    v_cofins: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    tp_ret: str | None = Field(None, pattern=r"^[0-9]$")


class TributosAproxIn(BaseModel):
    tipo: str = Field(pattern=r"^(PERCENTUAL|VALOR|SIMPLES|NAO)$")
    fed: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    est: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    mun: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    sn: Decimal | None = Field(None, ge=0, le=100, decimal_places=2)


class IbsCbsIn(BaseModel):
    c_ind_op: str | None = Field(None, pattern=r"^\d{6}$")
    ind_dest: str = Field("0", pattern=r"^[01]$")
    ind_final: str | None = Field(None, pattern=r"^[01]$")
    cst: str | None = Field(None, pattern=r"^\d{3}$")
    c_class_trib: str | None = Field(None, pattern=r"^\d{6}$")


class EmissionIn(BaseModel):
    competencia: dt.date
    valor: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    descricao: str | None = Field(None, max_length=2000)
    informacoes_complementares: str | None = Field(None, max_length=2000)
    tomador: TomadorIn | None = None
    c_trib_nac: str | None = Field(None, pattern=r"^\d{6}$")
    c_trib_mun: str | None = Field(None, pattern=r"^\d{3}$")
    c_nbs: str | None = Field(None, pattern=r"^\d{9}$")
    aliquota: Decimal | None = Field(None, ge=0, le=Decimal("9.99"))
    iss_retido: bool = False
    local_prestacao: str | None = Field(None, pattern=r"^\d{7}$")
    desconto_incondicionado: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    desconto_condicionado: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    trib_issqn: str = Field("1", pattern=r"^[124]$")
    tp_imunidade: str | None = Field(None, pattern=r"^[0-5]$")
    tp_ret_issqn: str | None = Field(None, pattern=r"^[123]$")
    pis_cofins: PisCofinsIn | None = None
    ret_irrf: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    ret_csll: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    ret_cp: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    tributos_aproximados: TributosAproxIn | None = None
    ibscbs: IbsCbsIn | None = None


def _emission_data(body: EmissionIn) -> dict:
    d = body.model_dump()
    if d.get("tomador") and d["tomador"].get("endereco"):
        d["tomador"]["endereco"]["cep"] = only_digits(d["tomador"]["endereco"]["cep"])
        if len(d["tomador"]["endereco"]["cep"]) != 8:
            raise DomainError("CEP do tomador deve ter 8 dígitos.")
    return d


@router.post(P + "/nfse/emissions/preview")
def preview_emission(body: EmissionIn, ctx: CompanyCtx = Depends(require("fiscal.emitir"))):
    """Visualizar: monta e valida a DPS sem assinar nem transmitir (o número não é consumido)."""
    out = emi.preview(ctx.db, ctx.company, _emission_data(body))
    ctx.db.rollback()
    return out


@router.post(P + "/nfse/emissions", status_code=201)
def create_emission(body: EmissionIn, ctx: CompanyCtx = Depends(require("fiscal.emitir"))):
    em = emi.emit(ctx.db, ctx.company, ctx.user, _emission_data(body))
    ctx.db.commit()
    return emission_out(em)


@router.get(P + "/nfse/emissions/load")
def load_emitted_note(numero: str, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    """Carregar dados da nota fiscal: preenche a tela a partir de uma NFS-e já emitida (pelo número)."""
    return emi.load_note(ctx.db, ctx.company, numero)


@router.get(P + "/nfse/tomadores")
def search_tomadores(q: str = "", ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    return {"tomadores": emi.search_tomadores(ctx.db, ctx.company, q[:100])}


@router.get(P + "/nfse/tomador")
def find_tomador(documento: str, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    return emi.find_tomador(ctx.db, ctx.company, documento)


@router.get(P + "/cep/{cep}")
def find_cep(cep: str, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    return emi.lookup_cep(cep)


class EmailIn(BaseModel):
    para: list[str] = Field(min_length=1, max_length=5)


@router.post(P + "/nfse/emissions/{em_id}/email")
def email_emission(em_id: int, body: EmailIn, ctx: CompanyCtx = Depends(require("fiscal.emitir"))):
    em = emi.emission(ctx.db, ctx.company, em_id)
    emi.send_email(ctx.db, ctx.company, ctx.user, em, body.para)
    ctx.db.commit()
    return emission_out(em)


@router.post(P + "/nfse/emissions/{em_id}/check")
def check_emission(em_id: int, ctx: CompanyCtx = Depends(require("fiscal.emitir"))):
    em = emi.check(ctx.db, ctx.company, ctx.user, emi.emission(ctx.db, ctx.company, em_id))
    ctx.db.commit()
    return emission_out(em)


class CancelIn(BaseModel):
    motivo: str = Field(pattern=r"^[129]$")
    justificativa: str = Field(min_length=15, max_length=255)


@router.post(P + "/nfse/emissions/{em_id}/cancel")
def cancel_emission(em_id: int, body: CancelIn, ctx: CompanyCtx = Depends(require("fiscal.emitir"))):
    em = emi.cancel(ctx.db, ctx.company, ctx.user, emi.emission(ctx.db, ctx.company, em_id), body.motivo, body.justificativa)
    ctx.db.commit()
    return emission_out(em)


@router.get(P + "/nfse/emissions/{em_id}/xml")
def emission_xml(em_id: int, ctx: CompanyCtx = Depends(require("fiscal.ver"))):
    em = emi.emission(ctx.db, ctx.company, em_id)
    return Response(em.dps_xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{em.dps_id}.xml"'})
