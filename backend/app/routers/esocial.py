"""eSocial por empresa: configuração, geração dos eventos, envio em lote e consulta do processamento."""
from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.deps import CompanyCtx, require
from app.models import Certificate, Employee, ESocialBatch, ESocialDownload, ESocialEvent, ESocialImportJob, ESocialStatus
from app.services import certificates as certs
from app.services import esocial as svc
from app.services import esocial_import as imp
from app.services.common import DomainError, audit, only_digits, valid_cnpj, valid_cpf

router = APIRouter(tags=["eSocial"])
P = "/api/companies/{company_id}/esocial"


def config_out(ctx: CompanyCtx) -> dict:
    cfg = svc.config_for(ctx.db, ctx.company)
    cert = ctx.db.get(Certificate, cfg.certificate_id) if cfg.certificate_id else None
    return {
        "ambiente": cfg.environment, "ambiente_nome": svc.AMBIENTES[cfg.environment],
        "certificado": {"id": cert.id, "nome": cert.label, "titular": cert.holder_name, "origem": cert.source.value,
                        **certs.validity(cert)} if cert else None,
        "class_trib": cfg.class_trib, "ind_des_folha": cfg.ind_des_folha, "ind_opt_reg_eletron": cfg.ind_opt_reg_eletron,
        "fpas": cfg.fpas, "cod_tercs": cfg.cod_tercs, "cnpj_sindicato": cfg.cnpj_sindicato, "data_base": cfg.data_base,
        "inicio": cfg.start_period, "ind_simples": (cfg.data or {}).get("ind_simples"),
        "pendencias": svc.config_problems(ctx.db, ctx.company, cfg),
        "motivos_afastamento": svc.MOTIVOS_AFAST,
    }


@router.get(P + "/config")
def get_config(ctx: CompanyCtx = Depends(require("esocial.ver"))):
    out = config_out(ctx)
    ctx.db.commit()
    return out


@router.get(P + "/certificates")
def usable_certificates(ctx: CompanyCtx = Depends(require("esocial.enviar"))):
    """Certificados ativos que podem assinar por esta empresa (os do escritório e os da própria empresa)."""
    rows = ctx.db.scalars(select(Certificate).where(Certificate.office_id == ctx.company.office_id, Certificate.active.is_(True),
                                                    (Certificate.company_id.is_(None)) | (Certificate.company_id == ctx.company_id))
                          .order_by(Certificate.not_after.desc()))
    return {"certificados": [{"id": c.id, "nome": c.label, "titular": c.holder_name, "documento": c.holder_doc,
                              "origem": c.source.value, "valido_ate": c.not_after, **certs.validity(c)} for c in rows]}


class ConfigIn(BaseModel):
    environment: int = Field(ge=1, le=2)
    certificate_id: int | None = None
    class_trib: str = Field(pattern=r"^(01|02|03|04|99)$")
    ind_des_folha: int = Field(0, ge=0, le=1)
    ind_opt_reg_eletron: int = Field(1, ge=0, le=1)
    fpas: str = Field(pattern=r"^\d{3}$")
    cod_tercs: str = Field(pattern=r"^\d{4}$")
    cnpj_sindicato: str = ""
    data_base: int | None = Field(None, ge=1, le=12)
    start_period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    ind_simples: int | None = Field(None, ge=1, le=3)
    confirm_production: bool = False


@router.put(P + "/config")
def put_config(body: ConfigIn, ctx: CompanyCtx = Depends(require("esocial.enviar"))):
    cfg = svc.config_for(ctx.db, ctx.company)
    if body.environment == 1 and cfg.environment != 1 and not body.confirm_production:
        raise DomainError("Para usar o ambiente de produção, confirme que os eventos terão efeito jurídico perante o eSocial.")
    if body.certificate_id is not None:
        cert = ctx.db.get(Certificate, body.certificate_id)
        if cert is None or cert.office_id != ctx.company.office_id or not cert.active:
            raise DomainError("Certificado não encontrado.", status_code=404)
        if cert.company_id not in (None, ctx.company_id):
            raise DomainError("Este certificado pertence a outra empresa.")
    # Opcional aqui: só a admissão (S-2200) e a alteração contratual (S-2206) precisam dele, e pode vir do funcionário
    # ou ser preenchido pela importação dos eventos já enviados ao eSocial.
    sind = only_digits(body.cnpj_sindicato) or None
    if sind and not valid_cnpj(sind):
        raise DomainError("CNPJ do sindicato inválido (confira os 14 dígitos).")
    before = {"ambiente": cfg.environment, "certificado": cfg.certificate_id}
    cfg.environment, cfg.certificate_id = body.environment, body.certificate_id
    cfg.class_trib, cfg.ind_des_folha, cfg.ind_opt_reg_eletron = body.class_trib, body.ind_des_folha, body.ind_opt_reg_eletron
    cfg.fpas, cfg.cod_tercs, cfg.cnpj_sindicato, cfg.data_base = body.fpas, body.cod_tercs, sind, body.data_base
    cfg.start_period = body.start_period
    cfg.data = {**(cfg.data or {}), "ind_simples": body.ind_simples}
    audit(ctx.db, ctx.user, "esocial.configurar", "company", ctx.company_id, company_id=ctx.company_id, before=before,
          after={"ambiente": cfg.environment, "certificado": cfg.certificate_id, "class_trib": cfg.class_trib})
    ctx.db.commit()
    return config_out(ctx)


# ------------------------------------------------------------------ dados do trabalhador

@router.put("/api/companies/{company_id}/employees/{emp_id}/esocial")
def put_employee_data(emp_id: int, body: dict, ctx: CompanyCtx = Depends(require("folha.editar"))):
    e = ctx.db.get(Employee, emp_id)
    if e is None or e.company_id != ctx.company_id:
        raise DomainError("Funcionário não encontrado.", status_code=404)
    e.esocial = svc.clean_employee_data(body)
    audit(ctx.db, ctx.user, "funcionario.esocial", "employee", e.id, company_id=ctx.company_id, after={"campos": sorted(e.esocial)})
    ctx.db.commit()
    return {"esocial": e.esocial, "pendencias": svc.employee_problems(e, svc.config_for(ctx.db, ctx.company))}


# ------------------------------------------------------------------ eventos

def event_out(ev: ESocialEvent, full: bool = False) -> dict:
    out = {"id": ev.id, "tipo": ev.event_type, "nome": svc.E.NOMES.get(ev.event_type, ev.event_type), "event_id": ev.event_id,
           "grupo": ev.group, "descricao": ev.description, "periodo": ev.period, "ambiente": ev.environment,
           "situacao": ev.status.value, "assinado": ev.signed, "erros": ev.errors or [], "lote_id": ev.batch_id,
           "recibo": ev.receipt, "criado_em": ev.created_at, "atualizado_em": ev.updated_at}
    if full:
        out["resposta_xml"] = ev.response_xml
    return out


@router.get(P + "/pending")
def pending(ctx: CompanyCtx = Depends(require("esocial.ver"))):
    out = svc.pending_suggestions(ctx.db, ctx.company)
    ctx.db.commit()
    return {"pendentes": out}


class GenerateIn(BaseModel):
    tipo: str = Field(pattern=r"^(TABELAS|S-2200|S-2206|S-2230|S-2299|S-1200|S-1210|S-1299)$")
    id: int | None = None
    periodo: str | None = None


@router.post(P + "/generate", status_code=201)
def generate(body: GenerateIn, ctx: CompanyCtx = Depends(require("esocial.gerar"))):
    db, c, u = ctx.db, ctx.company, ctx.user
    if body.tipo in ("S-2200", "S-2206", "S-2230", "S-2299") and body.id is None:
        raise DomainError("Informe o registro de origem do evento.")
    if body.tipo in ("S-1200", "S-1210", "S-1299") and not body.periodo:
        raise DomainError("Informe o período (AAAA-MM, ou AAAA para o 13º salário).")
    fn = {
        "TABELAS": lambda: svc.generate_tables(db, c, u),
        "S-2200": lambda: svc.generate_admission(db, c, u, body.id),
        "S-2206": lambda: svc.generate_contract_change(db, c, u, body.id),
        "S-2230": lambda: svc.generate_leave(db, c, u, body.id),
        "S-2299": lambda: svc.generate_termination(db, c, u, body.id),
        "S-1200": lambda: svc.generate_remuneration(db, c, u, body.periodo),
        "S-1210": lambda: svc.generate_payments(db, c, u, body.periodo),
        "S-1299": lambda: svc.generate_closing(db, c, u, body.periodo),
    }[body.tipo]
    res = fn()
    evs = res if isinstance(res, list) else [res]
    audit(db, u, "esocial.gerar", "company", c.id, company_id=c.id, after={"tipo": body.tipo, "eventos": [e.id for e in evs]})
    db.commit()
    return {"eventos": [event_out(e) for e in evs], "invalidos": sum(e.status == ESocialStatus.INVALIDO for e in evs)}


@router.get(P + "/events")
def list_events(situacao: str | None = None, tipo: str | None = None, todos_ambientes: bool = False,
                ctx: CompanyCtx = Depends(require("esocial.ver"))):
    cfg = svc.config_for(ctx.db, ctx.company)
    stmt = select(ESocialEvent).where(ESocialEvent.company_id == ctx.company_id)
    if not todos_ambientes:
        stmt = stmt.where(ESocialEvent.environment == cfg.environment)
    if situacao:
        stmt = stmt.where(ESocialEvent.status == ESocialStatus(situacao))
    else:
        stmt = stmt.where(ESocialEvent.status != ESocialStatus.SUBSTITUIDO)
    if tipo:
        stmt = stmt.where(ESocialEvent.event_type == tipo)
    rows = ctx.db.scalars(stmt.order_by(ESocialEvent.id.desc()).limit(500))
    out = [event_out(e) for e in rows]
    ctx.db.commit()
    return {"eventos": out}


def _event(ctx: CompanyCtx, ev_id: int) -> ESocialEvent:
    ev = ctx.db.get(ESocialEvent, ev_id)
    if ev is None or ev.company_id != ctx.company_id:
        raise DomainError("Evento não encontrado.", status_code=404)
    return ev


@router.get(P + "/events/{ev_id}")
def get_event(ev_id: int, ctx: CompanyCtx = Depends(require("esocial.ver"))):
    return event_out(_event(ctx, ev_id), True)


@router.get(P + "/events/{ev_id}/xml")
def event_xml(ev_id: int, ctx: CompanyCtx = Depends(require("esocial.ver"))):
    ev = _event(ctx, ev_id)
    return Response(ev.xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{ev.event_type}-{ev.event_id}.xml"'})


# ------------------------------------------------------------------ envio e lotes

class SendIn(BaseModel):
    event_ids: list[int] | None = None


def batch_out(b: ESocialBatch, events: list[ESocialEvent] | None = None) -> dict:
    out = {"id": b.id, "ambiente": b.environment, "grupo": b.group, "protocolo": b.protocol, "situacao": b.status,
           "codigo_resposta": b.response_code, "mensagem": b.response_message, "enviado_em": b.sent_at,
           "processado_em": b.processed_at}
    if events is not None:
        out["eventos"] = [event_out(e) for e in events]
    return out


@router.post(P + "/send")
def send(body: SendIn, ctx: CompanyCtx = Depends(require("esocial.enviar"))):
    batches = svc.send(ctx.db, ctx.company, ctx.user, body.event_ids)
    ctx.db.commit()
    return {"lotes": [batch_out(b) for b in batches]}


@router.get(P + "/batches")
def list_batches(ctx: CompanyCtx = Depends(require("esocial.ver"))):
    rows = ctx.db.scalars(select(ESocialBatch).where(ESocialBatch.company_id == ctx.company_id)
                          .order_by(ESocialBatch.id.desc()).limit(200))
    return {"lotes": [batch_out(b) for b in rows]}


def _batch(ctx: CompanyCtx, batch_id: int) -> ESocialBatch:
    b = ctx.db.get(ESocialBatch, batch_id)
    if b is None or b.company_id != ctx.company_id:
        raise DomainError("Lote não encontrado.", status_code=404)
    return b


@router.get(P + "/batches/{batch_id}")
def get_batch(batch_id: int, ctx: CompanyCtx = Depends(require("esocial.ver"))):
    b = _batch(ctx, batch_id)
    evs = list(ctx.db.scalars(select(ESocialEvent).where(ESocialEvent.batch_id == b.id).order_by(ESocialEvent.id)))
    return batch_out(b, evs)


@router.post(P + "/batches/{batch_id}/query")
def query_batch(batch_id: int, ctx: CompanyCtx = Depends(require("esocial.enviar"))):
    b = _batch(ctx, batch_id)
    if b.status != "ENVIADO" or not b.protocol:
        raise DomainError("Só lotes recebidos pelo eSocial e ainda não processados podem ser consultados.")
    svc.query(ctx.db, b, ctx.user)
    ctx.db.commit()
    evs = list(ctx.db.scalars(select(ESocialEvent).where(ESocialEvent.batch_id == b.id).order_by(ESocialEvent.id)))
    return batch_out(b, evs)


# ------------------------------------------------------------------ importação do que já está no eSocial

class FetchIn(BaseModel):
    ambiente: int = Field(1, ge=1, le=2)
    inicio: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    fim: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    tabelas: bool = True
    periodicos: bool = True
    trabalhadores: bool = True
    cpfs: list[str] = []


def job_out(j) -> dict:
    c = j.counts or {}
    return {"id": j.id, "situacao": j.status, "progresso": j.progress, "registro": j.log or [],
            "contagem": {k: v for k, v in c.items() if k not in ("fila", "pendentes")},
            "etapas_restantes": len(c.get("fila") or []) + (1 if c.get("pendentes") else 0),
            "parametros": {k: v for k, v in (j.params or {}).items() if k != "cpfs"}, "iniciada_em": j.created_at,
            "concluida_em": j.finished_at}


@router.post(P + "/import/fetch", status_code=202)
def import_fetch(body: FetchIn, ctx: CompanyCtx = Depends(require("esocial.enviar"))):
    if body.inicio > body.fim:
        raise DomainError("O mês inicial deve ser anterior ao final.")
    if body.inicio < "2018-01":
        raise DomainError("O eSocial começou em 2018: use um mês a partir de 2018-01.")
    cpfs = []
    for c in body.cpfs:
        d = only_digits(c)
        if d and not valid_cpf(d):
            raise DomainError(f"CPF inválido: {c}")
        if d:
            cpfs.append(d)
    params = body.model_dump() | {"cpfs": cpfs}
    job = imp.start_job(ctx.db, ctx.company, ctx.user, params)
    return job_out(job)


@router.get(P + "/import/jobs")
def import_jobs(ctx: CompanyCtx = Depends(require("esocial.ver"))):
    rows = ctx.db.scalars(select(ESocialImportJob).where(ESocialImportJob.company_id == ctx.company_id)
                          .order_by(ESocialImportJob.id.desc()).limit(10))
    return {"buscas": [job_out(j) for j in rows]}


@router.post(P + "/import/jobs/{job_id}/cancel")
def import_cancel(job_id: int, ctx: CompanyCtx = Depends(require("esocial.enviar"))):
    return job_out(imp.cancel_job(ctx.db, ctx.company, ctx.user, job_id))


@router.post(P + "/import/files")
async def import_files(files: list[UploadFile] = File(...), ctx: CompanyCtx = Depends(require("esocial.gerar"))):
    data = []
    total = 0
    for f in files[:200]:
        b = await f.read(imp.MAX_ZIP_BYTES + 1)
        total += len(b)
        if total > imp.MAX_ZIP_BYTES:
            raise DomainError("Arquivos grandes demais: envie no máximo 50 MB por vez.")
        data.append((f.filename or "arquivo.xml", b))
    res = imp.read_files(ctx.db, ctx.company, ctx.user, data)
    ctx.db.commit()
    return res


@router.get(P + "/import/events")
def import_events(situacao: str | None = None, ctx: CompanyCtx = Depends(require("esocial.ver"))):
    stmt = select(ESocialDownload).where(ESocialDownload.company_id == ctx.company_id)
    if situacao:
        stmt = stmt.where(ESocialDownload.status == situacao)
    rows = ctx.db.scalars(stmt.order_by(ESocialDownload.id.desc()).limit(1000)).all()
    counts = dict(ctx.db.execute(select(ESocialDownload.status, func.count()).where(ESocialDownload.company_id == ctx.company_id)
                                 .group_by(ESocialDownload.status)).all())
    return {"contagem": counts, "eventos": [
        {"id": r.id, "tipo": r.event_type, "nome": svc.E.NOMES.get(r.event_type, r.event_type), "event_id": r.event_id,
         "recibo": r.receipt, "origem": r.source, "ambiente": r.environment, "situacao": r.status, "mensagem": r.message,
         "resumo": r.data or {}, "funcionario_id": r.employee_id, "baixado_em": r.created_at} for r in rows]}


@router.get(P + "/import/events/{dl_id}/xml")
def import_event_xml(dl_id: int, ctx: CompanyCtx = Depends(require("esocial.ver"))):
    r = ctx.db.get(ESocialDownload, dl_id)
    if r is None or r.company_id != ctx.company_id:
        raise DomainError("Evento não encontrado.", status_code=404)
    return Response(r.xml, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{r.event_type}-{r.event_id}.xml"'})


@router.post(P + "/import/apply")
def import_apply(ctx: CompanyCtx = Depends(require("esocial.gerar"))):
    res = imp.apply(ctx.db, ctx.company, ctx.user)
    ctx.db.commit()
    return res


@router.post(P + "/import/registrations")
def import_registrations(ctx: CompanyCtx = Depends(require("folha.editar"))):
    from app.services.payroll_import import complete_registrations
    res = complete_registrations(ctx.db, ctx.company, ctx.user)
    ctx.db.commit()
    return res


@router.get(P + "/import/payrolls")
def import_payrolls(periodo: str | None = None, ctx: CompanyCtx = Depends(require("folha.ver"))):
    return imp.payroll_history(ctx.db, ctx.company, periodo)
