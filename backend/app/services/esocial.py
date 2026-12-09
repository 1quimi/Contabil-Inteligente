"""eSocial: geração dos eventos a partir do cadastro e da folha, validação, assinatura, envio em lote e consulta.

Nada é simulado: o envio só acontece com certificado A1 válido, configuração completa e resposta real dos serviços
do eSocial. Os ambientes são o de produção restrita (testes oficiais, sem efeito jurídico) e o de produção.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal

from lxml import etree
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.esocial import eventos as E
from app.esocial.rubricas import ID_TABELA, RUBRICAS, codigo_esocial
from app.models import (
    Certificate,
    Company,
    ContractType,
    Dependent,
    DependentRelation,
    Employee,
    EmployeeEvent,
    EmployeeStatus,
    ESocialBatch,
    ESocialConfig,
    ESocialEvent,
    ESocialStatus,
    PayrollRun,
    PayrollSettings,
    Payslip,
    RunKind,
    RunStatus,
    TaxRegime,
    User,
    WorkerKind,
)
from app.services import certificates as certs
from app.services.common import DomainError, audit, only_digits, valid_cnpj
from app.services.payroll_calc import notice_days

URLS = {
    1: {"envio": "https://webservices.envio.esocial.gov.br/servicos/empregador/enviarloteeventos/WsEnviarLoteEventos.svc",
        "consulta": "https://webservices.consulta.esocial.gov.br/servicos/empregador/consultarloteeventos/WsConsultarLoteEventos.svc"},
    2: {"envio": "https://webservices.producaorestrita.esocial.gov.br/servicos/empregador/enviarloteeventos/WsEnviarLoteEventos.svc",
        "consulta": "https://webservices.producaorestrita.esocial.gov.br/servicos/empregador/consultarloteeventos/WsConsultarLoteEventos.svc"},
}
AMBIENTES = {1: "Produção", 2: "Produção restrita (testes)"}
NS_ENVIO_WS = "http://www.esocial.gov.br/servicos/empregador/lote/eventos/envio/v1_1_0"
NS_CONSULTA_WS = "http://www.esocial.gov.br/servicos/empregador/lote/eventos/envio/consulta/retornoProcessamento/v1_1_0"
ACTION_ENVIO = NS_ENVIO_WS + "/ServicoEnviarLoteEventos/EnviarLoteEventos"
ACTION_CONSULTA = NS_CONSULTA_WS + "/ServicoConsultarLoteEventos/ConsultarLoteEventos"
LOTACAO = "LOT01"


def lotacao(cfg) -> str:
    """Código da lotação tributária: o já existente no eSocial (importado) ou o padrão do sistema."""
    return (cfg.data or {}).get("cod_lotacao") or LOTACAO

MOTIVO_DESLIG = {"SEM_JUSTA_CAUSA": "02", "JUSTA_CAUSA": "01", "PEDIDO_DEMISSAO": "07", "TERMINO_CONTRATO": "06", "ACORDO": "33"}
TIPO_DEP = {DependentRelation.CONJUGE: "01", DependentRelation.COMPANHEIRO: "02", DependentRelation.FILHO: "03",
            DependentRelation.ENTEADO: "03", DependentRelation.PAI_MAE: "09", DependentRelation.OUTRO: "99"}
MOTIVOS_AFAST = {"01": "Acidente/doença do trabalho", "03": "Acidente/doença não relacionada ao trabalho",
                 "07": "Licença para acompanhamento de membro da família enfermo", "15": "Gozo de férias",
                 "17": "Licença maternidade", "21": "Licença não remunerada ou suspensão contratual"}
EMP_FIELDS = ("sexo", "raca_cor", "est_civ", "grau_instr", "pais_nascto", "pais_nac", "logradouro", "numero", "complemento",
              "bairro", "cep", "cod_municipio", "uf", "telefone", "cod_categ", "tp_jornada", "dsc_jorn", "cnpj_sindicato")
# Campos pessoais que, alterados depois da admissão/início, vão ao eSocial pelo S-2205
PERSONAL_FIELDS = {"sexo": "sexo", "raca_cor": "raça/cor", "est_civ": "estado civil", "grau_instr": "grau de instrução",
                   "pais_nac": "nacionalidade", "logradouro": "endereço", "numero": "endereço", "complemento": "endereço",
                   "bairro": "endereço", "cep": "endereço", "cod_municipio": "endereço", "uf": "endereço", "telefone": "telefone"}
KEEP_FIELDS = ("tsv_matricula", "mtv_deslig_tsv")
UFS = {"AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ",
       "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"}


# ------------------------------------------------------------------ configuração

# Sugestão inicial da classificação tributária (Tabela 08). No Simples Nacional a classificação (01/02/03) depende do
# anexo e da substituição da contribuição previdenciária, então fica para o contador escolher.
_CLASS_TRIB = {TaxRegime.MEI: "04", TaxRegime.LUCRO_PRESUMIDO: "99", TaxRegime.LUCRO_REAL: "99",
               TaxRegime.LUCRO_ARBITRADO: "99"}

def config_for(db: Session, company: Company) -> ESocialConfig:
    c = db.get(ESocialConfig, company.id)
    if c is None:
        c = ESocialConfig(company_id=company.id, environment=2, ind_des_folha=0, ind_opt_reg_eletron=1, data={},
                          class_trib=_CLASS_TRIB.get(company.regime_tributario))
        db.add(c)
        db.flush()
    return c


def employer(company: Company) -> dict:
    return {"tpInsc": 1, "nrInsc": company.cnpj[:8]}


def config_problems(db: Session, company: Company, cfg: ESocialConfig) -> list[str]:
    p = []
    if not cfg.class_trib:
        p.append("Classificação tributária (Tabela 08) não informada.")
    if not cfg.fpas or not cfg.cod_tercs:
        p.append("FPAS e código de terceiros (Tabela 04) não informados.")
    if not cfg.start_period:
        p.append("Mês de início das informações no eSocial não informado.")
    if not company.cnae_principal:
        p.append("CNAE principal da empresa não cadastrado.")
    cert = db.get(Certificate, cfg.certificate_id) if cfg.certificate_id else None
    if cert is None:
        p.append("Nenhum certificado digital escolhido para esta empresa.")
    elif not certs.validity(cert)["valido"]:
        p.append("O certificado escolhido está fora da validade.")
    return p


SIND_PROBLEM = "CNPJ do sindicato da categoria (no cadastro do funcionário ou na configuração do eSocial; se a empresa já enviou admissões, a importação do eSocial preenche sozinho)"


def employee_problems(e: Employee, cfg: ESocialConfig | None = None) -> list[str]:
    d = e.esocial or {}
    p = []
    if e.kind == WorkerKind.SOCIO:
        if not e.birth_date:
            p.append("data de nascimento")
        return p
    if not d.get("cnpj_sindicato") and not (cfg and cfg.cnpj_sindicato):
        p.append(SIND_PROBLEM)
    for k, label in (("sexo", "sexo"), ("raca_cor", "raça/cor"), ("grau_instr", "grau de instrução"), ("logradouro", "logradouro"),
                     ("cep", "CEP"), ("cod_municipio", "código IBGE do município"), ("uf", "UF"), ("dsc_jorn", "descrição da jornada")):
        if not d.get(k):
            p.append(label)
    if not e.birth_date:
        p.append("data de nascimento")
    return p


def clean_employee_data(data: dict) -> dict:
    out = {}
    for k in EMP_FIELDS:
        v = data.get(k)
        if v in (None, ""):
            continue
        v = str(v).strip()
        if k in ("cep", "cod_municipio", "cnpj_sindicato", "telefone"):
            v = only_digits(v)
        if k == "uf":
            v = v.upper()
            if v not in UFS:
                raise DomainError("UF inválida.")
        if k == "sexo" and v not in ("M", "F"):
            raise DomainError("Sexo deve ser M ou F.")
        if k == "cep" and len(v) != 8:
            raise DomainError("CEP deve ter 8 dígitos.")
        if k == "cod_municipio" and len(v) != 7:
            raise DomainError("Código IBGE do município deve ter 7 dígitos.")
        if k == "cnpj_sindicato" and not valid_cnpj(v):
            raise DomainError("CNPJ do sindicato inválido (confira os 14 dígitos).")
        out[k] = v
    return out


# ------------------------------------------------------------------ registro dos eventos

def _now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


def _new_id(db: Session, company: Company) -> str:
    seq = (db.scalar(select(func.count(ESocialEvent.id))) or 0) + 1
    return E.event_id(1, company.cnpj[:8], _now(), seq % 100000)


ATIVOS_EXCLUIDOS = (ESocialStatus.SUBSTITUIDO, ESocialStatus.RETIFICADO, ESocialStatus.EXCLUIDO)


def _store(db: Session, company: Company, user: User | None, event_type: str, reference: str, description: str, data: dict,
           *, employee_id: int | None = None, period: str | None = None, skip_sent: bool = False, retificar: bool = False,
           ref_receipt: str | None = None) -> ESocialEvent | None:
    """Gera, valida e guarda o evento. Com `retificar`, gera a retificação (indRetif=2) do último evento aceito da
    referência; o aceito continua valendo até a retificação ser aceita."""
    cfg = config_for(db, company)
    current = db.scalars(select(ESocialEvent).where(ESocialEvent.company_id == company.id, ESocialEvent.reference == reference,
                                                    ESocialEvent.environment == cfg.environment,
                                                    ESocialEvent.status.not_in(ATIVOS_EXCLUIDOS))).all()
    if any(ev.status == ESocialStatus.ENVIADO for ev in current):
        if skip_sent:
            return None
        raise DomainError(f"Já há um {event_type} desta referência aguardando processamento no eSocial. Consulte o lote antes "
                          "de gerar outro.", status_code=409)
    accepted = sorted((ev for ev in current if ev.status == ESocialStatus.ACEITO), key=lambda ev: ev.id)
    if accepted:
        if skip_sent:
            return None
        if not retificar:
            raise DomainError(f"{event_type} já aceito pelo eSocial para esta referência. Para corrigir, use Retificar no "
                              "evento aceito (ou Excluir, que envia o S-3000).", status_code=409)
        if event_type not in E.RETIFICAVEIS:
            raise DomainError(f"O {event_type} não admite retificação.")
        last = accepted[-1]
        if not last.receipt:
            raise DomainError("O evento aceito não tem número de recibo guardado; não é possível retificá-lo pelo sistema.")
        data = {**data, "nrRecibo": last.receipt}
        ref_receipt = last.receipt
    elif retificar:
        raise DomainError("Não há evento aceito pelo eSocial para retificar; gere o evento normalmente.")
    if E.EVENTOS[event_type][1] == 3 and event_type not in ("S-1298", "S-1299") and period and period_closed(db, company, period):
        raise DomainError(f"O período {period} está fechado no eSocial (S-1299 aceito). Gere e envie a reabertura (S-1298) "
                          "antes de alterar os eventos do período.", status_code=409)
    evt_id = _new_id(db, company)
    xml = E.BUILDERS[event_type](evt_id, cfg.environment, employer(company), data)
    errors = E.validate_event(event_type, xml)
    for ev in current:
        if ev.status != ESocialStatus.ACEITO:
            ev.status = ESocialStatus.SUBSTITUIDO
    ev = ESocialEvent(company_id=company.id, event_type=event_type, event_id=evt_id, group=E.EVENTOS[event_type][1],
                      reference=reference, description=description[:300], employee_id=employee_id, period=period,
                      environment=cfg.environment, xml=xml.decode("utf-8"), signed=False,
                      status=ESocialStatus.INVALIDO if errors else ESocialStatus.PENDENTE, errors=errors,
                      ref_receipt=ref_receipt, created_by=user.id if user else None)
    db.add(ev)
    db.flush()
    return ev


def _closing_events(db: Session, company: Company, period: str) -> list[ESocialEvent]:
    cfg = config_for(db, company)
    return db.scalars(select(ESocialEvent).where(
        ESocialEvent.company_id == company.id, ESocialEvent.environment == cfg.environment, ESocialEvent.period == period,
        ESocialEvent.event_type.in_(["S-1299", "S-1298"]),
        ESocialEvent.status.in_([ESocialStatus.ENVIADO, ESocialStatus.ACEITO])).order_by(ESocialEvent.id)).all()


def period_closed(db: Session, company: Company, period: str) -> bool:
    """Fechado = o último fechamento/reabertura transmitido do período é um S-1299."""
    evs = _closing_events(db, company, period)
    return bool(evs) and evs[-1].event_type == "S-1299"


def _require_config(db: Session, company: Company) -> ESocialConfig:
    cfg = config_for(db, company)
    probs = [p for p in config_problems(db, company, cfg) if "certificado" not in p]
    if probs:
        raise DomainError("Complete a configuração do eSocial: " + " ".join(probs))
    return cfg


def _payroll_settings(db: Session, company_id: int) -> PayrollSettings | None:
    return db.get(PayrollSettings, company_id)


# ------------------------------------------------------------------ tabelas

def generate_tables(db: Session, company: Company, user: User) -> list[ESocialEvent]:
    cfg = _require_config(db, company)
    ps = _payroll_settings(db, company.id)
    out = [
        _store(db, company, user, "S-1000", "S-1000", "Informações do empregador",
               {"iniValid": cfg.start_period, "classTrib": cfg.class_trib, "indDesFolha": cfg.ind_des_folha,
                "indOptRegEletron": cfg.ind_opt_reg_eletron}, skip_sent=True),
    ]
    rat = None
    if ps and ps.rat_pct in (Decimal("1"), Decimal("2"), Decimal("3")):
        rat = int(ps.rat_pct)
    out.append(_store(db, company, user, "S-1005", f"S-1005:{company.cnpj}", "Estabelecimento matriz",
                      {"cnpj": company.cnpj, "iniValid": cfg.start_period, "cnae": company.cnae_principal,
                       "aliqRat": rat, "fap": ps.fap.quantize(Decimal("0.0001")) if (ps and rat) else None}, skip_sent=True))
    out.append(_store(db, company, user, "S-1020", f"S-1020:{lotacao(cfg)}", "Lotação tributária da empresa",
                      {"codLotacao": lotacao(cfg), "iniValid": cfg.start_period, "fpas": cfg.fpas, "codTercs": cfg.cod_tercs}, skip_sent=True))
    for r in RUBRICAS.values():
        out.append(_store(db, company, user, "S-1010", f"S-1010:{r.codigo}", f"Rubrica {r.codigo} - {r.descricao}",
                          {"rubrica": r, "ideTabRubr": ID_TABELA, "iniValid": cfg.start_period}, skip_sent=True))
    # Tabelas já transmitidas (ou importadas do eSocial) não são geradas de novo; só o que falta.
    out = [e for e in out if e is not None]
    if not out:
        raise DomainError("As tabelas já foram transmitidas ao eSocial; não há o que gerar.", status_code=409)
    audit(db, user, "esocial.gerar_tabelas", "company", company.id, company_id=company.id, after={"eventos": len(out)})
    return out


# ------------------------------------------------------------------ trabalhador

def _categ(e: Employee) -> int:
    d = e.esocial or {}
    if d.get("cod_categ"):
        return int(d["cod_categ"])
    if e.kind == WorkerKind.SOCIO:
        return 723
    return 103 if e.contract_type == ContractType.APRENDIZ else 101


def _contract_data(db: Session, company: Company, cfg: ESocialConfig, e: Employee, salary: Decimal, job: str, cbo: str | None) -> dict:
    d = e.esocial or {}
    determinado = e.contract_type in (ContractType.DETERMINADO, ContractType.EXPERIENCIA)
    if determinado and not e.contract_end:
        raise DomainError("Contrato por prazo determinado sem data de término.")
    sind = d.get("cnpj_sindicato") or cfg.cnpj_sindicato
    if not sind:
        raise DomainError(f"Falta o {SIND_PROBLEM}.")
    return {"cargo": job, "cbo": cbo, "codCateg": _categ(e), "salario": salary, "tpContr": 2 if determinado else 1,
            "dtTerm": e.contract_end if determinado else None, "cnpjEstab": company.cnpj, "qtdHrsSem": e.weekly_hours,
            "tpJornada": int(d.get("tp_jornada") or 9), "dscJorn": d.get("dsc_jorn"), "tmpParc": 0,
            "cnpjSindicato": sind, "dtBase": cfg.data_base,
            "aprendiz": e.contract_type == ContractType.APRENDIZ}


def _employee(db: Session, company: Company, emp_id: int) -> Employee:
    e = db.get(Employee, emp_id)
    if e is None or e.company_id != company.id:
        raise DomainError("Funcionário não encontrado.", status_code=404)
    return e


def _worker(db: Session, e: Employee) -> dict:
    """Dados pessoais do trabalhador (S-2200, S-2205, S-2300) a partir do cadastro."""
    d = e.esocial or {}
    deps = db.scalars(select(Dependent).where(Dependent.employee_id == e.id, Dependent.active.is_(True))).all()
    for dep in deps:
        if not dep.birth_date:
            raise DomainError(f"Informe a data de nascimento do dependente {dep.name}.")
    end = None
    if d.get("logradouro") and d.get("cep") and d.get("cod_municipio") and d.get("uf"):
        end = {"logradouro": d["logradouro"], "numero": d.get("numero"), "complemento": d.get("complemento"),
               "bairro": d.get("bairro"), "cep": d["cep"], "codMunic": d["cod_municipio"], "uf": d["uf"]}
    return {
        "cpf": e.cpf, "nome": e.name, "sexo": d.get("sexo"), "racaCor": d.get("raca_cor"), "estCiv": d.get("est_civ"),
        "grauInstr": d.get("grau_instr"), "dtNascto": e.birth_date, "paisNascto": d.get("pais_nascto"), "paisNac": d.get("pais_nac"),
        "endereco": end,
        "dependentes": [{"tpDep": TIPO_DEP[x.relation], "nome": x.name, "dtNascto": x.birth_date, "cpf": x.cpf, "irrf": x.irrf}
                        for x in deps],
        "telefone": d.get("telefone"), "email": e.email,
    }


def tsv_problems(e: Employee) -> list[str]:
    """O que falta no cadastro do sócio/diretor para o S-2300 (trabalhador sem vínculo)."""
    d = e.esocial or {}
    p = [label for k, label in (("sexo", "sexo"), ("raca_cor", "raça/cor"), ("grau_instr", "grau de instrução")) if not d.get(k)]
    if not e.birth_date:
        p.append("data de nascimento")
    return p


def generate_admission(db: Session, company: Company, user: User, emp_id: int, retificar: bool = False) -> ESocialEvent:
    cfg = _require_config(db, company)
    e = _employee(db, company, emp_id)
    if e.kind != WorkerKind.EMPREGADO:
        raise DomainError("Sócios (pró-labore) não têm admissão no eSocial; entram na remuneração (S-1200).")
    probs = employee_problems(e, cfg)
    if probs:
        raise DomainError("Complete o cadastro do funcionário para o eSocial: " + ", ".join(probs) + ".")
    first = db.scalar(select(EmployeeEvent).where(EmployeeEvent.employee_id == e.id, EmployeeEvent.kind == "ADMISSAO"))
    salary = Decimal(str((first.data or {}).get("salario"))) if first and (first.data or {}).get("salario") else e.salary
    job = (first.data or {}).get("cargo") if first and (first.data or {}).get("cargo") else e.job_title
    data = {
        "trabalhador": _worker(db, e),
        "matricula": e.registration, "dtAdm": e.admission_date, "cadIni": False,
        **_contract_data(db, company, cfg, e, salary, job, e.cbo),
    }
    return _store(db, company, user, "S-2200", f"S-2200:emp:{e.id}", f"Admissão de {e.name}", data, employee_id=e.id,
                  retificar=retificar)


def generate_contract_change(db: Session, company: Company, user: User, history_id: int, retificar: bool = False) -> ESocialEvent:
    cfg = _require_config(db, company)
    h = db.get(EmployeeEvent, history_id)
    e = _employee(db, company, h.employee_id) if h else None
    if h is None or h.kind not in ("SALARIO", "CARGO"):
        raise DomainError("Alteração contratual não encontrada.", status_code=404)
    hd = h.data or {}
    salary = Decimal(hd["para"]) if h.kind == "SALARIO" else e.salary
    job = hd["para"] if h.kind == "CARGO" else e.job_title
    cbo = hd.get("cbo") or e.cbo
    data = {"cpf": e.cpf, "matricula": e.registration, "dtAlteracao": h.date, "dscAlt": h.description[:150],
            **_contract_data(db, company, cfg, e, salary, job, cbo)}
    return _store(db, company, user, "S-2206", f"S-2206:hist:{h.id}", f"Alteração contratual de {e.name} em {h.date:%d/%m/%Y}",
                  data, employee_id=e.id, retificar=retificar)


def generate_leave(db: Session, company: Company, user: User, history_id: int, retificar: bool = False) -> ESocialEvent:
    _require_config(db, company)
    h = db.get(EmployeeEvent, history_id)
    e = _employee(db, company, h.employee_id) if h else None
    if h is None or h.kind not in ("AFASTAMENTO", "RETORNO"):
        raise DomainError("Afastamento não encontrado.", status_code=404)
    inicio = h.kind == "AFASTAMENTO"
    code = (h.data or {}).get("cod_mot_afast")
    if inicio and not code:
        raise DomainError("Este afastamento não tem o motivo do eSocial (Tabela 18). Registre-o com o motivo.")
    data = {"cpf": e.cpf, "matricula": e.registration, "inicio": inicio, "data": h.date, "codMotAfast": code,
            "observacao": h.description[:255]}
    return _store(db, company, user, "S-2230", f"S-2230:hist:{h.id}",
                  f"{'Início' if inicio else 'Fim'} de afastamento de {e.name} em {h.date:%d/%m/%Y}", data, employee_id=e.id,
                  retificar=retificar)


def _items(slip: Payslip, run_kind: str) -> list[dict]:
    acc: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    qtd: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for it in slip.items:
        try:
            code = codigo_esocial(it, run_kind)
        except ValueError as ex:
            raise DomainError(str(ex))
        if code:
            acc[code] += Decimal(it["valor"])
            m = re.match(r"\s*(\d+(?:[.,]\d+)?)\s*(h|dias?)\b", it.get("referencia") or "")
            if code in QTD_RUBRICAS and m and Decimal(it["valor"]) > 0:
                qtd[code] += Decimal(m.group(1).replace(",", "."))  # horas extras (horas) e faltas (dias)
    return [{"codRubr": c, "ideTabRubr": ID_TABELA, "qtdRubr": qtd[c].quantize(Decimal("0.01")) if qtd.get(c) else None, "vrRubr": v}
            for c, v in sorted(acc.items()) if v > 0]


QTD_RUBRICAS = {"002", "003", "501"}


def dm_dev(run: PayrollRun) -> str:
    return {"MENSAL": "FM", "FERIAS": "FE", "DECIMO_PRIMEIRA": "DA", "DECIMO_SEGUNDA": "DT", "RESCISAO": "RE"}[run.kind.value] + str(run.id)


def _ind_simples(cfg: ESocialConfig) -> int | None:
    return int((cfg.data or {}).get("ind_simples") or 1) if cfg.class_trib == "03" else None


def generate_termination(db: Session, company: Company, user: User, run_id: int, retificar: bool = False) -> ESocialEvent:
    cfg = _require_config(db, company)
    run = db.get(PayrollRun, run_id)
    if run is None or run.company_id != company.id or run.kind != RunKind.RESCISAO:
        raise DomainError("Rescisão não encontrada.", status_code=404)
    if run.status != RunStatus.FECHADA:
        raise DomainError("Feche o cálculo da rescisão antes de gerar o S-2299.")
    e = _employee(db, company, run.params["employee_id"])
    slip = db.scalar(select(Payslip).where(Payslip.run_id == run.id))
    end = date.fromisoformat(run.params["data_desligamento"])
    tipo = run.params["tipo"]
    indenizado = run.params.get("aviso") == "INDENIZADO" and tipo in ("SEM_JUSTA_CAUSA", "ACORDO")
    proj = date.fromordinal(end.toordinal() + notice_days(e.admission_date, end)) if indenizado else None
    data = {"cpf": e.cpf, "matricula": e.registration, "mtvDeslig": MOTIVO_DESLIG[tipo], "dtDeslig": end,
            "indPagtoAPI": indenizado, "dtProjFimAPI": proj, "ideDmDev": dm_dev(run),
            "estabLot": {"cnpj": company.cnpj, "codLotacao": lotacao(cfg)}, "itens": _items(slip, "RESCISAO"),
            "indSimples": _ind_simples(cfg)}
    return _store(db, company, user, "S-2299", f"S-2299:emp:{e.id}", f"Desligamento de {e.name} em {end:%d/%m/%Y}", data,
                  employee_id=e.id, retificar=retificar)


# ------------------------------------------------------------------ periódicos

def _period(period: str) -> tuple[int, str, date, date]:
    if re.fullmatch(r"\d{4}-\d{2}", period):
        y, m = map(int, period.split("-"))
        first = date(y, m, 1)
        last = date(y + (m == 12), m % 12 + 1, 1)
        return 1, period, first, last
    if re.fullmatch(r"\d{4}", period):
        return 2, period, date(int(period), 1, 1), date(int(period) + 1, 1, 1)
    raise DomainError("Período inválido: use AAAA-MM (mensal) ou AAAA (13º salário).")


def _tsv_sent(db: Session, company: Company, e: Employee) -> ESocialEvent | None:
    cfg = config_for(db, company)
    return db.scalar(select(ESocialEvent).where(
        ESocialEvent.company_id == company.id, ESocialEvent.environment == cfg.environment,
        ESocialEvent.reference == f"S-2300:emp:{e.id}", ESocialEvent.status.in_([ESocialStatus.ENVIADO, ESocialStatus.ACEITO]))
        .order_by(ESocialEvent.id.desc()).limit(1))


def generate_remuneration(db: Session, company: Company, user: User, period: str, *, only_employee: int | None = None,
                          retificar: bool = False) -> list[ESocialEvent]:
    cfg = _require_config(db, company)
    ind, per, first, last = _period(period)
    kinds = (RunKind.DECIMO_SEGUNDA,) if ind == 2 else (RunKind.MENSAL, RunKind.FERIAS, RunKind.DECIMO_PRIMEIRA)
    runs = db.scalars(select(PayrollRun).where(PayrollRun.company_id == company.id, PayrollRun.status == RunStatus.FECHADA,
                                               PayrollRun.kind.in_(kinds), PayrollRun.competence >= first,
                                               PayrollRun.competence < last)).all()
    if not runs:
        raise DomainError("Não há cálculos fechados nesse período.")
    by_emp: dict[int, list] = defaultdict(list)
    for run in runs:
        for s in db.scalars(select(Payslip).where(Payslip.run_id == run.id)):
            by_emp[s.employee_id].append((run, s))
    out = []
    for emp_id, pairs in by_emp.items():
        if only_employee is not None and emp_id != only_employee:
            continue
        e = db.get(Employee, emp_id)
        tsv = e.kind == WorkerKind.SOCIO and _tsv_sent(db, company, e) is not None
        if e.kind == WorkerKind.SOCIO and not tsv and not e.birth_date:
            raise DomainError(f"Informe a data de nascimento de {e.name} (exigida para sócios no S-1200).")
        devs = []
        for run, s in pairs:
            itens = _items(s, run.kind.value)
            if itens:
                devs.append({"ideDmDev": dm_dev(run), "codCateg": _categ(e), "itens": itens,
                             "matricula": e.registration if e.kind == WorkerKind.EMPREGADO else None})
        if not devs:
            continue
        data = {"cpf": e.cpf, "indApuracao": ind, "perApur": per, "estabLot": {"cnpj": company.cnpj, "codLotacao": lotacao(cfg)},
                "demonstrativos": devs, "indSimples": _ind_simples(cfg),
                # Sem S-2300 no eSocial, o S-1200 do sócio leva nome e nascimento (infoComplem).
                "infoComplem": {"nome": e.name, "dtNascto": e.birth_date} if e.kind == WorkerKind.SOCIO and not tsv else None}
        out.append(_store(db, company, user, "S-1200", f"S-1200:{per}:emp:{e.id}", f"Remuneração de {e.name} ({per})", data,
                          employee_id=e.id, period=per, retificar=retificar))
    if only_employee is not None and not out:
        raise DomainError("Não há remuneração deste trabalhador nos cálculos fechados do período.")
    return out


def generate_payments(db: Session, company: Company, user: User, period: str, *, only_employee: int | None = None,
                      retificar: bool = False) -> list[ESocialEvent]:
    _require_config(db, company)
    ind, per, first, last = _period(period)
    if ind != 1:
        raise DomainError("Pagamentos (S-1210) são sempre mensais: informe AAAA-MM.")
    runs = db.scalars(select(PayrollRun).where(PayrollRun.company_id == company.id, PayrollRun.status == RunStatus.FECHADA,
                                               PayrollRun.payment_date >= first, PayrollRun.payment_date < last)).all()
    if not runs:
        raise DomainError("Não há pagamentos de cálculos fechados nesse mês.")
    by_emp: dict[int, list] = defaultdict(list)
    for run in runs:
        for s in db.scalars(select(Payslip).where(Payslip.run_id == run.id)):
            if s.net > 0:
                ref = str(run.competence.year) if run.kind == RunKind.DECIMO_SEGUNDA else f"{run.competence:%Y-%m}"
                by_emp[s.employee_id].append({"dtPgto": run.payment_date, "tpPgto": 2 if run.kind == RunKind.RESCISAO else 1,
                                              "perRef": ref, "ideDmDev": dm_dev(run), "vrLiq": s.net})
    out = []
    for emp_id, pays in by_emp.items():
        if only_employee is not None and emp_id != only_employee:
            continue
        e = db.get(Employee, emp_id)
        out.append(_store(db, company, user, "S-1210", f"S-1210:{per}:emp:{e.id}", f"Pagamentos a {e.name} ({per})",
                          {"cpf": e.cpf, "perApur": per, "pagamentos": pays}, employee_id=e.id, period=per, retificar=retificar))
    if only_employee is not None and not out:
        raise DomainError("Não há pagamentos a este trabalhador nos cálculos fechados do mês.")
    return out


def generate_closing(db: Session, company: Company, user: User, period: str, trans_dctfweb: bool = True) -> ESocialEvent:
    """S-1299. Com trans_dctfweb, pede à Receita a transmissão imediata da DCTFWeb do período (campo transDCTFWeb);
    obrigatório para classificação tributária 04 (MEI). O DARF continua sendo emitido na DCTFWeb (e-CAC)."""
    _require_config(db, company)
    ind, per, _, _ = _period(period)
    cfg = config_for(db, company)
    if period_closed(db, company, per):
        raise DomainError(f"O período {per} já está fechado no eSocial.", status_code=409)

    def has(t):
        return bool(db.scalar(select(ESocialEvent.id).where(
            ESocialEvent.company_id == company.id, ESocialEvent.event_type == t, ESocialEvent.period == per,
            ESocialEvent.environment == cfg.environment,
            ESocialEvent.status.in_([ESocialStatus.PENDENTE, ESocialStatus.ENVIADO, ESocialStatus.ACEITO]))))
    data = {"indApuracao": ind, "perApur": per, "evtRemun": has("S-1200"), "evtPgtos": has("S-1210") if ind == 1 else False,
            "evtInfoComplPer": has("S-1280"),
            # transDCTFWeb só existe a partir de 10/2021 (e vale também para o 13º, período AAAA)
            "transDCTFWeb": (trans_dctfweb or cfg.class_trib == "04") and per >= "2021-10"}
    n = sum(ev.event_type == "S-1299" for ev in _closing_events(db, company, per))
    ref = f"S-1299:{per}" if n == 0 else f"S-1299:{per}:{n + 1}"  # novo fechamento depois de uma reabertura
    return _store(db, company, user, "S-1299", ref, f"Fechamento dos eventos periódicos ({per})"
                  + (" após reabertura" if n else ""), data, period=per)


def generate_reopening(db: Session, company: Company, user: User, period: str) -> ESocialEvent:
    """S-1298: reabre um período fechado para retificar ou excluir eventos periódicos; depois, feche de novo (S-1299)."""
    _require_config(db, company)
    ind, per, _, _ = _period(period)
    evs = _closing_events(db, company, per)
    if not evs or evs[-1].event_type != "S-1299":
        raise DomainError(f"O período {per} não está fechado no eSocial; não há o que reabrir.")
    if evs[-1].status != ESocialStatus.ACEITO:
        raise DomainError("O fechamento do período ainda está aguardando processamento no eSocial.")
    n = sum(ev.event_type == "S-1298" for ev in evs)
    return _store(db, company, user, "S-1298", f"S-1298:{per}:{n + 1}", f"Reabertura dos eventos periódicos ({per})",
                  {"indApuracao": ind, "perApur": per}, period=per)


def generate_complementary(db: Session, company: Company, user: User, period: str, info: dict | None = None,
                           retificar: bool = False) -> ESocialEvent:
    """S-1280: contribuição previdenciária substituída (desoneração) e atividades concomitantes do Simples (anexo IV)."""
    cfg = _require_config(db, company)
    ind, per, _, _ = _period(period)
    saved = dict((cfg.data or {}).get("s1280") or {})
    if info is None:
        info = saved.get(per)
        if not info:
            raise DomainError("Não há dados do S-1280 guardados para este período.")
    subst = info.get("ind_subst_patr")
    fator = info.get("fator_mes")
    if not subst and fator in (None, ""):
        raise DomainError("Informe a substituição da contribuição patronal ou os fatores de atividades concomitantes.")
    if subst and cfg.class_trib not in ("02", "03", "99"):
        raise DomainError("A substituição da contribuição patronal não se aplica à classificação tributária da empresa.")
    if fator not in (None, "") and cfg.class_trib != "03":
        raise DomainError("Os fatores de atividades concomitantes só se aplicam ao Simples Nacional com tributação "
                          "substituída e não substituída (classificação 03).")
    clean = {"ind_subst_patr": int(subst) if subst else None,
             "perc_red_contrib": str(Decimal(str(info.get("perc_red_contrib") or 0))) if subst else None,
             "fator_mes": str(Decimal(str(fator))) if fator not in (None, "") else None,
             "fator_13": str(Decimal(str(info.get("fator_13") or 0))) if fator not in (None, "") else None}
    data = {"indApuracao": ind, "perApur": per, "indSubstPatr": clean["ind_subst_patr"],
            "percRedContrib": Decimal(clean["perc_red_contrib"]) if subst else None,
            "fatorMes": Decimal(clean["fator_mes"]) if clean["fator_mes"] else None,
            "fator13": Decimal(clean["fator_13"]) if clean["fator_13"] else None}
    ev = _store(db, company, user, "S-1280", f"S-1280:{per}", f"Informações complementares aos periódicos ({per})", data,
                period=per, retificar=retificar)
    saved[per] = clean
    cfg.data = {**(cfg.data or {}), "s1280": saved}
    return ev


# ------------------------------------------------------------------ dados cadastrais e trabalhador sem vínculo

def generate_registration_change(db: Session, company: Company, user: User, history_id: int,
                                 retificar: bool = False) -> ESocialEvent:
    """S-2205: dados pessoais (nome, endereço, escolaridade, dependentes...) alterados depois da admissão/início."""
    cfg = _require_config(db, company)
    h = db.get(EmployeeEvent, history_id)
    e = _employee(db, company, h.employee_id) if h else None
    if h is None or h.kind != "CADASTRAL":
        raise DomainError("Alteração cadastral não encontrada.", status_code=404)
    probs = employee_problems(e, cfg) if e.kind == WorkerKind.EMPREGADO else tsv_problems(e)
    probs = [p for p in probs if p != SIND_PROBLEM]
    if probs:
        raise DomainError("Complete o cadastro para o eSocial: " + ", ".join(probs) + ".")
    return _store(db, company, user, "S-2205", f"S-2205:hist:{h.id}", f"Alteração cadastral de {e.name} em {h.date:%d/%m/%Y}",
                  {"trabalhador": _worker(db, e), "dtAlteracao": h.date}, employee_id=e.id, retificar=retificar)


def generate_tsv_start(db: Session, company: Company, user: User, emp_id: int, retificar: bool = False) -> ESocialEvent:
    """S-2300: início do sócio/diretor (contribuinte individual) como trabalhador sem vínculo de emprego."""
    _require_config(db, company)
    e = _employee(db, company, emp_id)
    if e.kind != WorkerKind.SOCIO:
        raise DomainError("O S-2300 é para sócios e diretores; empregados usam a admissão (S-2200).")
    probs = tsv_problems(e)
    if probs:
        raise DomainError("Complete os dados do eSocial do sócio: " + ", ".join(probs) + ".")
    categ = _categ(e)
    data = {"trabalhador": _worker(db, e), "codCateg": categ, "dtInicio": e.admission_date, "cadIni": False,
            "matricula": (e.esocial or {}).get("tsv_matricula"), "cargo": e.job_title, "cbo": e.cbo,
            # remuneração e opção pelo FGTS: diretores não empregados (721 com FGTS, 722 sem FGTS)
            "salario": e.salary if categ in (721, 722) else None,
            "dtOpcFGTS": e.admission_date if categ == 721 else None}
    return _store(db, company, user, "S-2300", f"S-2300:emp:{e.id}", f"Início de {e.name} (sem vínculo, categoria {categ})",
                  data, employee_id=e.id, retificar=retificar)


MOTIVOS_TSV = {"01": "Exoneração do diretor não empregado sem justa causa", "02": "Término de mandato do diretor não empregado",
               "03": "Exoneração a pedido de diretor não empregado", "04": "Exoneração do diretor não empregado por culpa recíproca ou força maior",
               "05": "Morte do diretor não empregado", "06": "Exoneração do diretor não empregado por falência, encerramento ou supressão de parte da empresa",
               "07": "Mudança de CPF", "99": "Outros"}


def generate_tsv_end(db: Session, company: Company, user: User, emp_id: int, retificar: bool = False) -> ESocialEvent:
    """S-2399: término do sócio/diretor sem vínculo (data e motivo registrados no cadastro)."""
    _require_config(db, company)
    e = _employee(db, company, emp_id)
    if e.kind != WorkerKind.SOCIO:
        raise DomainError("O S-2399 é para sócios e diretores; empregados usam o desligamento (S-2299).")
    if not e.termination_date:
        raise DomainError("Registre o encerramento do sócio/diretor (data e motivo) antes de gerar o S-2399.")
    if _tsv_sent(db, company, e) is None:
        raise DomainError("O início deste trabalhador (S-2300) não foi enviado ao eSocial; não há término a informar.")
    mtv = (e.esocial or {}).get("mtv_deslig_tsv")
    if _categ(e) == 721 and not mtv:
        raise DomainError("Para diretor não empregado com FGTS (721) informe o motivo do término.")
    data = {"cpf": e.cpf, "matricula": (e.esocial or {}).get("tsv_matricula"), "codCateg": _categ(e), "dtTerm": e.termination_date,
            "mtvDesligTSV": mtv}
    return _store(db, company, user, "S-2399", f"S-2399:emp:{e.id}", f"Término de {e.name} em {e.termination_date:%d/%m/%Y}",
                  data, employee_id=e.id, retificar=retificar)


# ------------------------------------------------------------------ SST

def _ide_vinculo(e: Employee) -> dict:
    if e.kind == WorkerKind.EMPREGADO:
        return {"cpf": e.cpf, "matricula": e.registration}
    return {"cpf": e.cpf, "matricula": (e.esocial or {}).get("tsv_matricula"), "codCateg": _categ(e)}


def generate_sst(db: Session, company: Company, user: User, record_id: int, retificar: bool = False) -> ESocialEvent:
    from app.models import SstRecord

    _require_config(db, company)
    r = db.get(SstRecord, record_id)
    if r is None or r.company_id != company.id:
        raise DomainError("Registro de SST não encontrado.", status_code=404)
    e = _employee(db, company, r.employee_id)
    d = r.data or {}
    base = _ide_vinculo(e)
    if r.kind == "S-2210":
        data = {**base, "cat": d["cat"], "local": d["local"], "atestado": d["atestado"]}
        desc = f"CAT de {e.name} (acidente em {r.date:%d/%m/%Y})"
    elif r.kind == "S-2220":
        data = {**base, "aso": d}
        desc = f"ASO de {e.name} em {r.date:%d/%m/%Y}"
    else:
        data = {**base, "risco": {**d, "cnpjAmb": d.get("cnpjAmb") or company.cnpj}}
        desc = f"Condições ambientais de {e.name} desde {r.date:%d/%m/%Y}"
    return _store(db, company, user, r.kind, f"{r.kind}:sst:{r.id}", desc, _dates(data), employee_id=e.id, retificar=retificar)


def _dates(v):
    """Datas guardadas como texto ISO no JSON voltam a ser date para o XML."""
    if isinstance(v, dict):
        return {k: _dates(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_dates(x) for x in v]
    if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return date.fromisoformat(v)
    return v


# ------------------------------------------------------------------ retificação e exclusão de eventos aceitos

def _accepted_event(db: Session, company: Company, ev_id: int) -> ESocialEvent:
    ev = db.get(ESocialEvent, ev_id)
    if ev is None or ev.company_id != company.id:
        raise DomainError("Evento não encontrado.", status_code=404)
    if ev.status != ESocialStatus.ACEITO or not ev.receipt:
        raise DomainError("Só eventos aceitos pelo eSocial (com recibo) podem ser retificados ou excluídos.")
    return ev


def _ref_id(ref: str) -> int:
    return int(ref.rsplit(":", 1)[1])


def rectify(db: Session, company: Company, user: User, ev_id: int) -> ESocialEvent:
    """Gera a retificação (indRetif=2) com os dados atuais do cadastro, da folha ou do registro de SST."""
    ev = _accepted_event(db, company, ev_id)
    t, ref = ev.event_type, ev.reference
    if t not in E.RETIFICAVEIS:
        raise DomainError(f"O {t} não admite retificação." + (" Tabelas são corrigidas por alteração." if ev.group == 1 else ""))
    if t == "S-2200" and ref.startswith("S-2200:emp:"):
        return generate_admission(db, company, user, _ref_id(ref), retificar=True)
    if t == "S-2205" and ref.startswith("S-2205:hist:"):
        return generate_registration_change(db, company, user, _ref_id(ref), retificar=True)
    if t == "S-2206" and ref.startswith("S-2206:hist:"):
        return generate_contract_change(db, company, user, _ref_id(ref), retificar=True)
    if t == "S-2230" and ref.startswith("S-2230:hist:"):
        return generate_leave(db, company, user, _ref_id(ref), retificar=True)
    if t == "S-2299" and ref.startswith("S-2299:emp:"):
        emp_id = _ref_id(ref)
        run = db.scalars(select(PayrollRun).where(PayrollRun.company_id == company.id, PayrollRun.kind == RunKind.RESCISAO,
                                                  PayrollRun.status == RunStatus.FECHADA).order_by(PayrollRun.id.desc())).all()
        run = next((r for r in run if r.params.get("employee_id") == emp_id), None)
        if run is None:
            raise DomainError("A rescisão deste desligamento não está no sistema (evento importado); retifique-o no portal do eSocial.")
        return generate_termination(db, company, user, run.id, retificar=True)
    if t == "S-2300" and ref.startswith("S-2300:emp:"):
        return generate_tsv_start(db, company, user, _ref_id(ref), retificar=True)
    if t == "S-2399" and ref.startswith("S-2399:emp:"):
        return generate_tsv_end(db, company, user, _ref_id(ref), retificar=True)
    if t in ("S-2210", "S-2220", "S-2240") and ":sst:" in ref:
        return generate_sst(db, company, user, _ref_id(ref), retificar=True)
    if t in ("S-1200", "S-1210") and ":emp:" in ref:
        per = ref.split(":")[1]
        fn = generate_remuneration if t == "S-1200" else generate_payments
        return fn(db, company, user, per, only_employee=_ref_id(ref), retificar=True)[0]
    if t == "S-1280":
        return generate_complementary(db, company, user, ref.split(":")[1], None, retificar=True)
    raise DomainError("Este evento foi importado sem correspondência no cadastro do sistema; retifique-o no portal do eSocial.")


def exclude(db: Session, company: Company, user: User, ev_id: int) -> ESocialEvent:
    """S-3000: pede ao eSocial a exclusão de um evento aceito (por exemplo, enviado por engano)."""
    _require_config(db, company)
    ev = _accepted_event(db, company, ev_id)
    if ev.event_type not in E.EXCLUIVEIS:
        raise DomainError(f"O {ev.event_type} não pode ser excluído pelo S-3000."
                          + (" Tabelas são excluídas pelo próprio evento de tabela." if ev.group == 1 else ""))
    root = _parse_response(ev.xml)
    cpf = (_text(root, "cpfTrab") or _text(root, "cpfBenef")) if root is not None else None
    per = ev.period or (_text(root, "perApur") if root is not None else None)
    data = {"tpEvento": ev.event_type, "nrRecEvt": ev.receipt}
    if ev.event_type != "S-1280":
        if not cpf:
            raise DomainError("CPF do trabalhador não encontrado no XML do evento.")
        data["cpf"] = cpf
    if ev.group == 3:
        if not per:
            raise DomainError("Período do evento não encontrado.")
        if period_closed(db, company, per):
            raise DomainError(f"O período {per} está fechado no eSocial. Gere e envie a reabertura (S-1298) antes da exclusão.",
                              status_code=409)
        data["perApur"] = per
        if ev.event_type != "S-1210":
            data["indApuracao"] = 2 if len(per) == 4 else 1
    return _store(db, company, user, "S-3000", f"S-3000:{ev.receipt}", f"Exclusão do {ev.event_type}: {ev.description}"[:300],
                  data, employee_id=ev.employee_id, period=per if ev.group == 3 else None, ref_receipt=ev.receipt)


def _on_accepted(db: Session, ev: ESocialEvent) -> None:
    """Retificação aceita: o evento retificado passa a RETIFICADO. Exclusão aceita: o excluído passa a EXCLUIDO."""
    if not ev.ref_receipt:
        return
    target = db.scalar(select(ESocialEvent).where(ESocialEvent.company_id == ev.company_id, ESocialEvent.receipt == ev.ref_receipt,
                                                  ESocialEvent.id != ev.id))
    if target is not None and target.status == ESocialStatus.ACEITO:
        target.status = ESocialStatus.EXCLUIDO if ev.event_type == "S-3000" else ESocialStatus.RETIFICADO
        if ev.event_type == "S-3000":  # retificações ainda não enviadas do evento excluído perdem o objeto
            for other in db.scalars(select(ESocialEvent).where(
                    ESocialEvent.company_id == ev.company_id, ESocialEvent.reference == target.reference,
                    ESocialEvent.environment == target.environment,
                    ESocialEvent.status.in_([ESocialStatus.PENDENTE, ESocialStatus.INVALIDO, ESocialStatus.REJEITADO]))):
                other.status = ESocialStatus.SUBSTITUIDO


def pending_suggestions(db: Session, company: Company) -> list[dict]:
    """O que ainda falta gerar (eventos não periódicos), a partir do cadastro, da folha e dos registros de SST."""
    from app.models import SstRecord

    cfg = config_for(db, company)
    rows = db.execute(select(ESocialEvent.reference, ESocialEvent.status).where(
        ESocialEvent.company_id == company.id, ESocialEvent.environment == cfg.environment,
        ESocialEvent.status.not_in(ATIVOS_EXCLUIDOS))).all()
    refs = {r for r, _ in rows}
    sent = {r for r, st in rows if st in (ESocialStatus.ENVIADO, ESocialStatus.ACEITO)}
    out = []
    if "S-1000" not in refs:
        out.append({"tipo": "TABELAS", "descricao": "Empregador, estabelecimento, lotação e rubricas (S-1000, S-1005, S-1020, S-1010)"})
    for e in db.scalars(select(Employee).where(Employee.company_id == company.id).order_by(Employee.name)):
        socio = e.kind == WorkerKind.SOCIO
        inicio = f"S-2300:emp:{e.id}" if socio else f"S-2200:emp:{e.id}"
        if inicio not in refs:
            if socio:
                out.append({"tipo": "S-2300", "id": e.id, "pendencias": tsv_problems(e),
                            "descricao": f"Início de {e.name} como sócio/diretor sem vínculo (categoria {_categ(e)})"})
            else:
                out.append({"tipo": "S-2200", "id": e.id, "descricao": f"Admissão de {e.name}", "pendencias": employee_problems(e, cfg)})
        hist = db.scalars(select(EmployeeEvent).where(EmployeeEvent.employee_id == e.id,
                                                      EmployeeEvent.kind.in_(["SALARIO", "CARGO", "AFASTAMENTO", "RETORNO", "CADASTRAL"]))
                          .order_by(EmployeeEvent.date, EmployeeEvent.id)).all()
        for h in hist:
            if h.kind == "CADASTRAL" or socio:
                continue
            t = "S-2206" if h.kind in ("SALARIO", "CARGO") else "S-2230"
            if f"{t}:hist:{h.id}" not in refs:
                out.append({"tipo": t, "id": h.id, "descricao": f"{h.description} ({e.name}, {h.date:%d/%m/%Y})"})
        # S-2205: só depois que a admissão/início foi transmitida; uma alteração cobre as anteriores (vai o cadastro atual).
        cad = [h for h in hist if h.kind == "CADASTRAL"]
        if cad and inicio in sent:
            done = max((h.id for h in cad if f"S-2205:hist:{h.id}" in refs), default=0)
            last = cad[-1] if cad[-1].id > done else None
            if last is not None:
                out.append({"tipo": "S-2205", "id": last.id, "descricao": f"Alteração de dados cadastrais de {e.name} ({last.date:%d/%m/%Y}): {last.description}"})
        if socio and e.termination_date and inicio in sent and f"S-2399:emp:{e.id}" not in refs:
            out.append({"tipo": "S-2399", "id": e.id, "descricao": f"Término de {e.name} em {e.termination_date:%d/%m/%Y}"})
    for run in db.scalars(select(PayrollRun).where(PayrollRun.company_id == company.id, PayrollRun.kind == RunKind.RESCISAO,
                                                   PayrollRun.status == RunStatus.FECHADA)):
        if f"S-2299:emp:{run.params['employee_id']}" not in refs:
            e = db.get(Employee, run.params["employee_id"])
            out.append({"tipo": "S-2299", "id": run.id, "descricao": f"Desligamento de {e.name}"})
    for r in db.scalars(select(SstRecord).where(SstRecord.company_id == company.id).order_by(SstRecord.date, SstRecord.id)):
        if f"{r.kind}:sst:{r.id}" not in refs:
            e = db.get(Employee, r.employee_id)
            out.append({"tipo": r.kind, "id": r.id, "descricao": f"{E.NOMES[r.kind]}: {e.name} ({r.date:%d/%m/%Y})"})
    return out


# ------------------------------------------------------------------ envio e consulta

def _soap(body_xml: bytes, ws_ns: str, op: str, param: str) -> bytes:
    soap = "http://schemas.xmlsoap.org/soap/envelope/"
    env = etree.Element(f"{{{soap}}}Envelope", nsmap={"soapenv": soap, "v1": ws_ns})
    etree.SubElement(env, f"{{{soap}}}Header")
    b = etree.SubElement(env, f"{{{soap}}}Body")
    o = etree.SubElement(b, f"{{{ws_ns}}}{op}")
    p = etree.SubElement(o, f"{{{ws_ns}}}{param}")
    p.append(etree.fromstring(body_xml))
    return etree.tostring(env, encoding="UTF-8", xml_declaration=True)


def _find(el, name):
    r = el.xpath(f".//*[local-name()='{name}']")
    return r[0] if r else None


def _text(el, name) -> str | None:
    f = _find(el, name) if el is not None else None
    return f.text.strip() if f is not None and f.text else None


def _ocorrencias(el) -> list[str]:
    out = []
    for o in el.xpath(".//*[local-name()='ocorrencia']"):
        out.append(" ".join(x for x in (f"[{_text(o, 'codigo') or ''}]", _text(o, "descricao") or "",
                                       f"({_text(o, 'localizacao')})" if _text(o, "localizacao") else "") if x).strip())
    return out


def _parse_response(text: str):
    try:
        return etree.fromstring(text.encode("utf-8"))
    except etree.XMLSyntaxError:
        return None


def transmitter(cert: Certificate, company: Company) -> dict:
    doc = cert.holder_doc or company.cnpj
    return {"tpInsc": 2 if len(doc) == 11 else 1, "nrInsc": doc}


def send(db: Session, company: Company, user: User, event_ids: list[int] | None = None) -> list[ESocialBatch]:
    cfg = config_for(db, company)
    probs = config_problems(db, company, cfg)
    if probs:
        raise DomainError("Envio bloqueado: " + " ".join(probs))
    cert = db.get(Certificate, cfg.certificate_id)
    stmt = select(ESocialEvent).where(ESocialEvent.company_id == company.id, ESocialEvent.status == ESocialStatus.PENDENTE,
                                      ESocialEvent.environment == cfg.environment)
    if event_ids:
        stmt = stmt.where(ESocialEvent.id.in_(event_ids))
    events = db.scalars(stmt.order_by(ESocialEvent.group, ESocialEvent.id)).all()
    if not events:
        raise DomainError("Nenhum evento pendente para enviar neste ambiente.")
    # O eSocial processa os lotes de forma assíncrona: tabelas (grupo 1) precisam estar processadas antes dos eventos
    # do trabalhador (grupo 2), e estes antes dos periódicos (grupo 3). Por isso cada envio leva só o menor grupo pendente.
    group = min(ev.group for ev in events)
    waiting = db.scalar(select(func.count(ESocialEvent.id)).where(
        ESocialEvent.company_id == company.id, ESocialEvent.environment == cfg.environment,
        ESocialEvent.status == ESocialStatus.ENVIADO, ESocialEvent.group < group))
    if waiting:
        raise DomainError(f"Há {waiting} evento(s) de um grupo anterior aguardando processamento no eSocial. "
                          "Consulte os lotes enviados e envie este grupo depois.")
    evs = [ev for ev in events if ev.group == group]
    signer = certs.signer_for(cert)
    out = []
    for i in range(0, len(evs), 50):
        out.append(_send_chunk(db, company, user, cfg, cert, signer, group, evs[i:i + 50]))
        db.commit()  # cada lote transmitido fica registrado mesmo que o seguinte falhe
    return out


def _send_chunk(db, company, user, cfg, cert, signer, group, evs) -> ESocialBatch:
    signed = []
    for ev in evs:
        xml = ev.xml.encode("utf-8")
        if not ev.signed:
            xml = signer.sign(xml)
            errs = E.validate_event(ev.event_type, xml, signed=True)
            if errs:
                ev.status, ev.errors = ESocialStatus.INVALIDO, errs
                continue
            ev.xml, ev.signed = xml.decode("utf-8"), True
        signed.append((ev.event_id, xml))
    certs.log_use(db, cert, user, "assinatura", f"{len(signed)} evento(s) do eSocial", company_id=company.id)
    if not signed:
        raise DomainError("Nenhum evento passou na validação após a assinatura.")
    lote = E.lote(group, employer(company), transmitter(cert, company), signed)
    lerrs = E.validate(lote, "comunicacao/EnvioLoteEventos-v1_1_1.xsd")
    if lerrs:
        raise DomainError("Lote inválido: " + "; ".join(lerrs[:3]))
    body = _soap(lote, NS_ENVIO_WS, "EnviarLoteEventos", "loteEventos")
    batch = ESocialBatch(company_id=company.id, environment=cfg.environment, group=group, certificate_id=cert.id, status="ERRO",
                         request_xml=lote.decode("utf-8"), sent_by=user.id if user else None)
    db.add(batch)
    db.flush()
    try:
        res = signer.post(URLS[cfg.environment]["envio"], body,
                          {"Content-Type": "text/xml;charset=UTF-8", "SOAPAction": f'"{ACTION_ENVIO}"'},
                          get_settings().esocial_ca_bundle or None)
    except Exception as ex:  # rede, TLS, Windows: registra e informa sem expor dados do certificado
        motivo = ex.message if isinstance(ex, DomainError) else f"{type(ex).__name__}: {str(ex)[:300]}"
        certs.log_use(db, cert, user, "transmissao", f"falha de conexão: {type(ex).__name__}", company_id=company.id, success=False)
        batch.response_message = f"Falha de conexão com o eSocial ({motivo})"[:1000]
        audit(db, user, "esocial.enviar", "esocial_batch", batch.id, company_id=company.id, after={"erro": batch.response_message})
        return batch
    batch.response_xml = res.body[:200000]
    root = _parse_response(res.body)
    code = _text(root, "cdResposta") if root is not None else None
    batch.response_code = code
    batch.response_message = (_text(root, "descResposta") if root is not None else None) or f"HTTP {res.status}"
    protocol = _text(root, "protocoloEnvio") if root is not None else None
    ocorr = _ocorrencias(root) if root is not None else []
    if ocorr:
        batch.response_message = (batch.response_message + " | " + " | ".join(ocorr))[:1000]
    certs.log_use(db, cert, user, "transmissao", f"lote grupo {group}: {code or res.status}", company_id=company.id,
                  success=code == "201")
    if code == "201" and protocol:
        batch.status, batch.protocol = "ENVIADO", protocol
        for ev in evs:
            if ev.signed and ev.status == ESocialStatus.PENDENTE:
                ev.status, ev.batch_id = ESocialStatus.ENVIADO, batch.id
    audit(db, user, "esocial.enviar", "esocial_batch", batch.id, company_id=company.id,
          after={"grupo": group, "eventos": len(signed), "resposta": code, "protocolo": protocol, "ambiente": cfg.environment})
    return batch


def query(db: Session, batch: ESocialBatch, user: User | None) -> ESocialBatch:
    if not batch.protocol:
        raise DomainError("Este lote não foi recebido pelo eSocial (sem protocolo).")
    cert = db.get(Certificate, batch.certificate_id)
    signer = certs.signer_for(cert)
    body = _soap(E.consulta(batch.protocol), NS_CONSULTA_WS, "ConsultarLoteEventos", "consulta")
    try:
        res = signer.post(URLS[batch.environment]["consulta"], body,
                          {"Content-Type": "text/xml;charset=UTF-8", "SOAPAction": f'"{ACTION_CONSULTA}"'},
                          get_settings().esocial_ca_bundle or None)
    except DomainError:
        raise
    except Exception as ex:
        certs.log_use(db, cert, user, "consulta", f"falha de conexão: {type(ex).__name__}", company_id=batch.company_id, success=False)
        raise DomainError(f"Falha de conexão com o eSocial ({type(ex).__name__}).")
    certs.log_use(db, cert, user, "consulta", f"protocolo {batch.protocol}", company_id=batch.company_id)
    batch.last_query_xml = res.body[:500000]
    root = _parse_response(res.body)
    if root is None:
        raise DomainError(f"Resposta inesperada do eSocial (HTTP {res.status}).")
    status = _find(root, "status")
    code = _text(status, "cdResposta") if status is not None else None
    batch.response_code = code
    batch.response_message = _text(status, "descResposta") if status is not None else None
    if code in ("101",):  # aguardando processamento
        return batch
    events = {ev.event_id: ev for ev in db.scalars(select(ESocialEvent).where(ESocialEvent.batch_id == batch.id))}
    for ret in root.xpath(".//*[local-name()='retornoEventos']/*[local-name()='evento']"):
        ev = events.get(ret.get("Id"))
        if ev is None:
            continue
        proc = _find(ret, "processamento")
        cd = _text(proc, "cdResposta") if proc is not None else None
        ev.response_xml = etree.tostring(ret, encoding="unicode")[:100000]
        ev.errors = _ocorrencias(ret)
        if cd in ("201", "202"):
            ev.status, ev.receipt = ESocialStatus.ACEITO, _text(ret, "nrRecibo")
            _on_accepted(db, ev)
        elif cd:
            ev.status = ESocialStatus.REJEITADO
    if code in ("201", "202") or (code and code.startswith(("3", "4", "5"))):
        batch.status = "PROCESSADO"
        batch.processed_at = datetime.now(timezone.utc)
    return batch


def poll_pending_batches(min_age_seconds: int = 60) -> int:
    """Consulta os lotes ENVIADO há mais de `min_age_seconds` (usado pela consulta automática em segundo plano)."""
    from datetime import timedelta

    from app.db import get_db

    gen = get_db()
    db = next(gen)
    n = 0
    try:
        limit = datetime.now(timezone.utc) - timedelta(seconds=min_age_seconds)
        ids = db.scalars(select(ESocialBatch.id).where(ESocialBatch.status == "ENVIADO", ESocialBatch.protocol.is_not(None),
                                                       ESocialBatch.sent_at < limit)).all()
        for bid in ids:
            batch = db.get(ESocialBatch, bid)
            try:
                query(db, batch, None)
                db.commit()
                n += 1
            except DomainError:
                db.rollback()
    finally:
        gen.close()
    return n
