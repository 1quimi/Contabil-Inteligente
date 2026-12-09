"""eSocial por empresa: configuração, geração dos eventos, envio em lote e consulta do processamento."""
from fastapi import APIRouter, Depends, File, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.deps import CompanyCtx, require
import datetime as dt
from decimal import Decimal
from typing import Literal

from app.models import (Certificate, Employee, EmployeeStatus, ESocialBatch, ESocialDownload, ESocialEvent, ESocialImportJob,
                        ESocialStatus, SstRecord, WorkerKind)
from app.services import employees as emp_svc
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
        "motivos_afastamento": svc.MOTIVOS_AFAST, "motivos_termino_tsv": svc.MOTIVOS_TSV,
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
    old = dict(e.esocial or {})
    new = svc.clean_employee_data(body)
    for k in svc.KEEP_FIELDS:  # dados de controle (vindos da importação ou do encerramento) não são campos do formulário
        if k in old:
            new[k] = old[k]
    e.esocial = new
    changed = [svc.PERSONAL_FIELDS[k] for k in svc.PERSONAL_FIELDS if (old.get(k) or None) != (new.get(k) or None)]
    if old:  # o primeiro preenchimento completa o cadastro; não é alteração a informar
        emp_svc.personal_change(ctx.db, e, changed, ctx.user)
    audit(ctx.db, ctx.user, "funcionario.esocial", "employee", e.id, company_id=ctx.company_id, after={"campos": sorted(e.esocial)})
    ctx.db.commit()
    return {"esocial": e.esocial, "pendencias": svc.employee_problems(e, svc.config_for(ctx.db, ctx.company))}


# ------------------------------------------------------------------ eventos

def event_out(ev: ESocialEvent, full: bool = False) -> dict:
    aceito = ev.status == ESocialStatus.ACEITO and bool(ev.receipt)
    out = {"id": ev.id, "tipo": ev.event_type, "nome": svc.E.NOMES.get(ev.event_type, ev.event_type), "event_id": ev.event_id,
           "grupo": ev.group, "descricao": ev.description, "periodo": ev.period, "ambiente": ev.environment,
           "situacao": ev.status.value, "assinado": ev.signed, "erros": ev.errors or [], "lote_id": ev.batch_id,
           "recibo": ev.receipt, "recibo_referenciado": ev.ref_receipt,
           "retificacao": bool(ev.ref_receipt) and ev.event_type != "S-3000",
           "pode_retificar": aceito and ev.event_type in svc.E.RETIFICAVEIS,
           "pode_excluir": aceito and ev.event_type in svc.E.EXCLUIVEIS,
           "criado_em": ev.created_at, "atualizado_em": ev.updated_at}
    if full:
        out["resposta_xml"] = ev.response_xml
    return out


@router.get(P + "/pending")
def pending(ctx: CompanyCtx = Depends(require("esocial.ver"))):
    out = svc.pending_suggestions(ctx.db, ctx.company)
    ctx.db.commit()
    return {"pendentes": out}


POR_ID = ("S-2200", "S-2205", "S-2206", "S-2230", "S-2299", "S-2300", "S-2399", "S-2210", "S-2220", "S-2240")
POR_PERIODO = ("S-1200", "S-1210", "S-1299", "S-1298", "S-1280")


class ComplementarIn(BaseModel):
    ind_subst_patr: int | None = Field(None, ge=1, le=2)
    perc_red_contrib: Decimal | None = Field(None, ge=0, le=100)
    fator_mes: Decimal | None = Field(None, ge=0, le=100)
    fator_13: Decimal | None = Field(None, ge=0, le=100)


class GenerateIn(BaseModel):
    tipo: str = Field(pattern=r"^(TABELAS|S-2200|S-2205|S-2206|S-2230|S-2299|S-2300|S-2399|S-2210|S-2220|S-2240|S-1200|S-1210|"
                              r"S-1280|S-1298|S-1299)$")
    id: int | None = None
    periodo: str | None = None
    complementar: ComplementarIn | None = None
    transmitir_dctfweb: bool = True  # S-1299: pede a transmissão imediata da DCTFWeb


@router.post(P + "/generate", status_code=201)
def generate(body: GenerateIn, ctx: CompanyCtx = Depends(require("esocial.gerar"))):
    db, c, u = ctx.db, ctx.company, ctx.user
    if body.tipo in POR_ID and body.id is None:
        raise DomainError("Informe o registro de origem do evento.")
    if body.tipo in POR_PERIODO and not body.periodo:
        raise DomainError("Informe o período (AAAA-MM, ou AAAA para o 13º salário).")
    fn = {
        "TABELAS": lambda: svc.generate_tables(db, c, u),
        "S-2200": lambda: svc.generate_admission(db, c, u, body.id),
        "S-2206": lambda: svc.generate_contract_change(db, c, u, body.id),
        "S-2230": lambda: svc.generate_leave(db, c, u, body.id),
        "S-2299": lambda: svc.generate_termination(db, c, u, body.id),
        "S-1200": lambda: svc.generate_remuneration(db, c, u, body.periodo),
        "S-1210": lambda: svc.generate_payments(db, c, u, body.periodo),
        "S-1299": lambda: svc.generate_closing(db, c, u, body.periodo, body.transmitir_dctfweb),
        "S-1298": lambda: svc.generate_reopening(db, c, u, body.periodo),
        "S-1280": lambda: svc.generate_complementary(db, c, u, body.periodo,
                                                     body.complementar.model_dump() if body.complementar else {}),
        "S-2205": lambda: svc.generate_registration_change(db, c, u, body.id),
        "S-2300": lambda: svc.generate_tsv_start(db, c, u, body.id),
        "S-2399": lambda: svc.generate_tsv_end(db, c, u, body.id),
        "S-2210": lambda: svc.generate_sst(db, c, u, body.id),
        "S-2220": lambda: svc.generate_sst(db, c, u, body.id),
        "S-2240": lambda: svc.generate_sst(db, c, u, body.id),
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


@router.post(P + "/events/{ev_id}/rectify", status_code=201)
def rectify_event(ev_id: int, ctx: CompanyCtx = Depends(require("esocial.gerar"))):
    """Gera a retificação de um evento aceito com os dados atuais (cadastro, folha ou registro de SST)."""
    ev = svc.rectify(ctx.db, ctx.company, ctx.user, ev_id)
    audit(ctx.db, ctx.user, "esocial.retificar", "esocial_event", ev_id, company_id=ctx.company_id, after={"novo": ev.id})
    ctx.db.commit()
    return event_out(ev)


@router.post(P + "/events/{ev_id}/exclude", status_code=201)
def exclude_event(ev_id: int, ctx: CompanyCtx = Depends(require("esocial.gerar"))):
    """Gera o S-3000 (exclusão) de um evento aceito. Nada é apagado: o evento passa a Excluído quando o S-3000 é aceito."""
    ev = svc.exclude(ctx.db, ctx.company, ctx.user, ev_id)
    audit(ctx.db, ctx.user, "esocial.excluir", "esocial_event", ev_id, company_id=ctx.company_id, after={"s3000": ev.id})
    ctx.db.commit()
    return event_out(ev)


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


@router.get(P + "/import/cpf-suggestions")
def import_cpf_suggestions(ctx: CompanyCtx = Depends(require("esocial.enviar"))):
    """CPFs que o sistema já conhece (extrato, cadastros, responsável) e ainda não são consultados sozinhos."""
    return {"automaticos": len(imp.known_cpfs(ctx.db, ctx.company)), "sugestoes": imp.cpf_suggestions(ctx.db, ctx.company)}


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


# ------------------------------------------------------------------ sócios e diretores: encerramento (S-2399)

class TsvEndIn(BaseModel):
    data: dt.date
    motivo: str | None = Field(None, pattern=r"^(0[1-7]|99)$")


@router.post("/api/companies/{company_id}/employees/{emp_id}/tsv-end")
def tsv_end(emp_id: int, body: TsvEndIn, ctx: CompanyCtx = Depends(require("folha.editar"))):
    """Encerra o sócio/diretor (fim do pró-labore): registra a data e o motivo para o S-2399."""
    e = ctx.db.get(Employee, emp_id)
    if e is None or e.company_id != ctx.company_id or e.kind != WorkerKind.SOCIO:
        raise DomainError("Sócio/diretor não encontrado.", status_code=404)
    if body.data < e.admission_date:
        raise DomainError("A data de término é anterior ao início.")
    e.termination_date, e.status = body.data, EmployeeStatus.DESLIGADO
    e.esocial = {**(e.esocial or {}), "mtv_deslig_tsv": body.motivo} if body.motivo else {
        k: v for k, v in (e.esocial or {}).items() if k != "mtv_deslig_tsv"}
    emp_svc.add_event(ctx.db, e, body.data, "TERMINO", "Término como sócio/diretor"
                      + (f": {svc.MOTIVOS_TSV[body.motivo]}" if body.motivo else ""), {"motivo": body.motivo}, ctx.user)
    audit(ctx.db, ctx.user, "socio.encerrar", "employee", e.id, company_id=ctx.company_id, after={"data": str(body.data)})
    ctx.db.commit()
    return {"id": e.id, "desligamento": e.termination_date}


# ------------------------------------------------------------------ SST (S-2210, S-2220, S-2240)

UF = r"^(AC|AL|AP|AM|BA|CE|DF|ES|GO|MA|MT|MS|MG|PA|PB|PR|PE|PI|RJ|RN|RS|RO|RR|SC|SP|SE|TO)$"


class ExameIn(BaseModel):
    dtExm: dt.date
    procRealizado: str = Field(pattern=r"^\d{4}$")
    obsProc: str | None = Field(None, max_length=999)
    ordExame: int | None = Field(None, ge=1, le=2)
    indResult: int | None = Field(None, ge=1, le=4)


class AsoIn(BaseModel):
    tpExameOcup: int = Field(ge=0, le=9)
    dtAso: dt.date
    resAso: int | None = Field(None, ge=1, le=2)
    exames: list[ExameIn] = Field(min_length=1, max_length=99)
    nmMed: str = Field(min_length=2, max_length=70)
    nrCRM: str | None = Field(None, max_length=10)
    ufCRM: str | None = Field(None, pattern=UF)
    cpfResp: str | None = None
    nmResp: str | None = Field(None, max_length=70)
    crmResp: str | None = Field(None, max_length=10)
    ufCrmResp: str | None = Field(None, pattern=UF)


class AgenteIn(BaseModel):
    codAgNoc: str = Field(pattern=r"^\d{2}\.\d{2}\.\d{3}$")
    dscAgNoc: str | None = Field(None, max_length=100)
    tpAval: int | None = Field(None, ge=1, le=2)
    intConc: Decimal | None = None
    limTol: Decimal | None = None
    unMed: int | None = Field(None, ge=1, le=15)
    tecMedicao: str | None = Field(None, max_length=40)
    utilizEPC: int | None = Field(None, ge=0, le=2)
    eficEpc: bool | None = None
    utilizEPI: int | None = Field(None, ge=0, le=2)
    eficEpi: bool | None = None


class RespIn(BaseModel):
    cpf: str
    ideOC: int | None = None
    dscOC: str | None = Field(None, max_length=20)
    nrOC: str | None = Field(None, max_length=14)
    ufOC: str | None = Field(None, pattern=UF)


class RiscoIn(BaseModel):
    dtIniCondicao: dt.date
    dtFimCondicao: dt.date | None = None
    localAmb: int = Field(1, ge=1, le=2)
    dscSetor: str = Field(min_length=1, max_length=100)
    cnpjAmb: str | None = None
    dscAtivDes: str = Field(min_length=1, max_length=999)
    agentes: list[AgenteIn] = Field(min_length=1, max_length=999)
    responsaveis: list[RespIn] = Field(min_length=1, max_length=99)
    obs: str | None = Field(None, max_length=999)


class CatIn(BaseModel):
    dtAcid: dt.date
    tpAcid: int = Field(ge=1, le=3)
    hrAcid: str | None = Field(None, pattern=r"^([01]\d|2[0-3])[0-5]\d$")
    hrsTrabAntesAcid: str | None = Field(None, pattern=r"^\d{2}[0-5]\d$")
    tpCat: int = Field(1, ge=1, le=3)
    indCatObito: bool = False
    dtObito: dt.date | None = None
    indComunPolicia: bool = False
    codSitGeradora: str = Field(pattern=r"^\d{9}$")
    iniciatCAT: int = Field(1, ge=1, le=3)
    obsCAT: str | None = Field(None, max_length=999)
    ultDiaTrab: dt.date | None = None
    houveAfast: bool | None = None
    codParteAting: str = Field(pattern=r"^\d{9}$")
    lateralidade: int = Field(ge=0, le=3)
    codAgntCausador: str = Field(pattern=r"^\d{9}$")
    nrRecCatOrig: str | None = Field(None, pattern=r"^1\.\d\.\d{19}$")


class LocalIn(BaseModel):
    tpLocal: int = Field(ge=1, le=9)
    dscLocal: str | None = Field(None, max_length=255)
    dscLograd: str = Field(min_length=1, max_length=100)
    nrLograd: str | None = Field(None, max_length=10)
    complemento: str | None = Field(None, max_length=30)
    bairro: str | None = Field(None, max_length=90)
    cep: str | None = Field(None, pattern=r"^\d{8}$")
    codMunic: str | None = Field(None, pattern=r"^\d{7}$")
    uf: str | None = Field(None, pattern=UF)
    cnpjLocal: str | None = None


class AtestadoIn(BaseModel):
    dtAtendimento: dt.date
    hrAtendimento: str = Field(pattern=r"^([01]\d|2[0-3])[0-5]\d$")
    indInternacao: bool
    durTrat: int = Field(ge=0, le=9999)
    indAfast: bool
    dscLesao: str = Field(pattern=r"^\d{9}$")
    dscCompLesao: str | None = Field(None, max_length=200)
    diagProvavel: str | None = Field(None, max_length=100)
    codCID: str = Field(pattern=r"^[A-Z]\d{2,3}$")
    observacao: str | None = Field(None, max_length=255)
    nmEmit: str = Field(min_length=2, max_length=70)
    ideOC: int = Field(ge=1, le=3)
    nrOC: str = Field(min_length=1, max_length=14)
    ufOC: str | None = Field(None, pattern=UF)


class CatRecordIn(BaseModel):
    cat: CatIn
    local: LocalIn
    atestado: AtestadoIn


class SstIn(BaseModel):
    employee_id: int
    tipo: Literal["S-2210", "S-2220", "S-2240"]
    cat: CatRecordIn | None = None
    aso: AsoIn | None = None
    risco: RiscoIn | None = None


def _sst_payload(ctx: CompanyCtx, body: SstIn) -> tuple[Employee, dt.date, dict]:
    e = ctx.db.get(Employee, body.employee_id)
    if e is None or e.company_id != ctx.company_id:
        raise DomainError("Trabalhador não encontrado.", status_code=404)
    part = {"S-2210": body.cat, "S-2220": body.aso, "S-2240": body.risco}[body.tipo]
    if part is None:
        raise DomainError("Preencha os dados do registro.")
    data = part.model_dump(mode="json", exclude_none=True)
    for r in data.get("responsaveis") or []:
        r["cpf"] = only_digits(r["cpf"])
        if not valid_cpf(r["cpf"]):
            raise DomainError("CPF do responsável pelos registros ambientais inválido.")
    if data.get("cpfResp"):
        data["cpfResp"] = only_digits(data["cpfResp"])
        if not valid_cpf(data["cpfResp"]):
            raise DomainError("CPF do médico responsável pelo PCMSO inválido.")
    for k in ("cnpjAmb",):
        if data.get(k):
            data[k] = only_digits(data[k])
            if not valid_cnpj(data[k]):
                raise DomainError("CNPJ do local do ambiente inválido.")
    if body.tipo == "S-2210" and data["local"].get("cnpjLocal"):
        data["local"]["cnpjLocal"] = only_digits(data["local"]["cnpjLocal"])
        if not valid_cnpj(data["local"]["cnpjLocal"]):
            raise DomainError("CNPJ do local do acidente inválido.")
    when = {"S-2210": lambda: body.cat.cat.dtAcid, "S-2220": lambda: body.aso.dtAso, "S-2240": lambda: body.risco.dtIniCondicao}[body.tipo]()
    return e, when, data


def sst_out(ctx: CompanyCtx, r: SstRecord) -> dict:
    e = ctx.db.get(Employee, r.employee_id)
    cfg = svc.config_for(ctx.db, ctx.company)
    ev = ctx.db.scalar(select(ESocialEvent).where(ESocialEvent.company_id == ctx.company_id, ESocialEvent.environment == cfg.environment,
                                                  ESocialEvent.reference == f"{r.kind}:sst:{r.id}",
                                                  ESocialEvent.status.not_in(svc.ATIVOS_EXCLUIDOS))
                       .order_by(ESocialEvent.id.desc()).limit(1))
    return {"id": r.id, "tipo": r.kind, "nome": svc.E.NOMES[r.kind], "funcionario_id": e.id, "funcionario": e.name, "data": r.date,
            "dados": r.data, "evento": event_out(ev) if ev else None, "atualizado_em": r.updated_at}


@router.get(P + "/sst")
def list_sst(ctx: CompanyCtx = Depends(require("esocial.ver"))):
    rows = ctx.db.scalars(select(SstRecord).where(SstRecord.company_id == ctx.company_id).order_by(SstRecord.date.desc(), SstRecord.id.desc()))
    out = [sst_out(ctx, r) for r in rows]
    ctx.db.commit()
    return {"registros": out}


@router.post(P + "/sst", status_code=201)
def create_sst(body: SstIn, ctx: CompanyCtx = Depends(require("esocial.gerar"))):
    e, when, data = _sst_payload(ctx, body)
    r = SstRecord(company_id=ctx.company_id, employee_id=e.id, kind=body.tipo, date=when, data=data, created_by=ctx.user.id)
    ctx.db.add(r)
    ctx.db.flush()
    audit(ctx.db, ctx.user, "sst.criar", "sst_record", r.id, company_id=ctx.company_id, after={"tipo": r.kind, "funcionario": e.id})
    ctx.db.commit()
    return sst_out(ctx, r)


@router.put(P + "/sst/{rid}")
def update_sst(rid: int, body: SstIn, ctx: CompanyCtx = Depends(require("esocial.gerar"))):
    """Corrige o registro. Se o evento já foi aceito, a correção vai ao eSocial por Retificar."""
    r = ctx.db.get(SstRecord, rid)
    if r is None or r.company_id != ctx.company_id:
        raise DomainError("Registro não encontrado.", status_code=404)
    if body.tipo != r.kind:
        raise DomainError("O tipo do registro não pode ser trocado.")
    e, when, data = _sst_payload(ctx, body)
    before = {"data": str(r.date)}
    r.employee_id, r.date, r.data = e.id, when, data
    audit(ctx.db, ctx.user, "sst.editar", "sst_record", r.id, company_id=ctx.company_id, before=before, after={"data": str(when)})
    ctx.db.commit()
    return sst_out(ctx, r)
