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


def _store(db: Session, company: Company, user: User | None, event_type: str, reference: str, description: str, data: dict,
           *, employee_id: int | None = None, period: str | None = None, skip_sent: bool = False) -> ESocialEvent | None:
    cfg = config_for(db, company)
    current = db.scalars(select(ESocialEvent).where(ESocialEvent.company_id == company.id, ESocialEvent.reference == reference,
                                                    ESocialEvent.environment == cfg.environment,
                                                    ESocialEvent.status != ESocialStatus.SUBSTITUIDO)).all()
    for ev in current:
        if ev.status in (ESocialStatus.ENVIADO, ESocialStatus.ACEITO):
            if skip_sent:
                return None
            raise DomainError(f"{event_type} já transmitido para esta referência ({ev.status.value.lower()}). "
                              "Retificação de eventos aceitos ainda não está disponível no sistema; faça-a no portal do eSocial.",
                              status_code=409)
    evt_id = _new_id(db, company)
    xml = E.BUILDERS[event_type](evt_id, cfg.environment, employer(company), data)
    errors = E.validate_event(event_type, xml)
    for ev in current:
        ev.status = ESocialStatus.SUBSTITUIDO
    ev = ESocialEvent(company_id=company.id, event_type=event_type, event_id=evt_id, group=E.EVENTOS[event_type][1],
                      reference=reference, description=description[:300], employee_id=employee_id, period=period,
                      environment=cfg.environment, xml=xml.decode("utf-8"), signed=False,
                      status=ESocialStatus.INVALIDO if errors else ESocialStatus.PENDENTE, errors=errors,
                      created_by=user.id if user else None)
    db.add(ev)
    db.flush()
    return ev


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


def generate_admission(db: Session, company: Company, user: User, emp_id: int) -> ESocialEvent:
    cfg = _require_config(db, company)
    e = _employee(db, company, emp_id)
    if e.kind != WorkerKind.EMPREGADO:
        raise DomainError("Sócios (pró-labore) não têm admissão no eSocial; entram na remuneração (S-1200).")
    probs = employee_problems(e, cfg)
    if probs:
        raise DomainError("Complete o cadastro do funcionário para o eSocial: " + ", ".join(probs) + ".")
    d = e.esocial
    deps = db.scalars(select(Dependent).where(Dependent.employee_id == e.id, Dependent.active.is_(True))).all()
    for dep in deps:
        if not dep.birth_date:
            raise DomainError(f"Informe a data de nascimento do dependente {dep.name}.")
    first = db.scalar(select(EmployeeEvent).where(EmployeeEvent.employee_id == e.id, EmployeeEvent.kind == "ADMISSAO"))
    salary = Decimal(str((first.data or {}).get("salario"))) if first and (first.data or {}).get("salario") else e.salary
    job = (first.data or {}).get("cargo") if first and (first.data or {}).get("cargo") else e.job_title
    data = {
        "trabalhador": {
            "cpf": e.cpf, "nome": e.name, "sexo": d["sexo"], "racaCor": d["raca_cor"], "estCiv": d.get("est_civ"),
            "grauInstr": d["grau_instr"], "dtNascto": e.birth_date, "paisNascto": d.get("pais_nascto"), "paisNac": d.get("pais_nac"),
            "endereco": {"logradouro": d["logradouro"], "numero": d.get("numero"), "complemento": d.get("complemento"),
                         "bairro": d.get("bairro"), "cep": d["cep"], "codMunic": d["cod_municipio"], "uf": d["uf"]},
            "dependentes": [{"tpDep": TIPO_DEP[x.relation], "nome": x.name, "dtNascto": x.birth_date, "cpf": x.cpf, "irrf": x.irrf}
                            for x in deps],
            "telefone": d.get("telefone"), "email": e.email,
        },
        "matricula": e.registration, "dtAdm": e.admission_date, "cadIni": False,
        **_contract_data(db, company, cfg, e, salary, job, e.cbo),
    }
    ev = _store(db, company, user, "S-2200", f"S-2200:emp:{e.id}", f"Admissão de {e.name}", data, employee_id=e.id)
    return ev


def generate_contract_change(db: Session, company: Company, user: User, history_id: int) -> ESocialEvent:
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
                  data, employee_id=e.id)


def generate_leave(db: Session, company: Company, user: User, history_id: int) -> ESocialEvent:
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
                  f"{'Início' if inicio else 'Fim'} de afastamento de {e.name} em {h.date:%d/%m/%Y}", data, employee_id=e.id)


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


def generate_termination(db: Session, company: Company, user: User, run_id: int) -> ESocialEvent:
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
                  employee_id=e.id)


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


def generate_remuneration(db: Session, company: Company, user: User, period: str) -> list[ESocialEvent]:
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
        e = db.get(Employee, emp_id)
        if e.kind == WorkerKind.SOCIO and not e.birth_date:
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
                "infoComplem": {"nome": e.name, "dtNascto": e.birth_date} if e.kind == WorkerKind.SOCIO else None}
        out.append(_store(db, company, user, "S-1200", f"S-1200:{per}:emp:{e.id}", f"Remuneração de {e.name} ({per})", data,
                          employee_id=e.id, period=per))
    return out


def generate_payments(db: Session, company: Company, user: User, period: str) -> list[ESocialEvent]:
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
        e = db.get(Employee, emp_id)
        out.append(_store(db, company, user, "S-1210", f"S-1210:{per}:emp:{e.id}", f"Pagamentos a {e.name} ({per})",
                          {"cpf": e.cpf, "perApur": per, "pagamentos": pays}, employee_id=e.id, period=per))
    return out


def generate_closing(db: Session, company: Company, user: User, period: str) -> ESocialEvent:
    _require_config(db, company)
    ind, per, _, _ = _period(period)
    cfg = config_for(db, company)

    def has(t):
        return bool(db.scalar(select(ESocialEvent.id).where(
            ESocialEvent.company_id == company.id, ESocialEvent.event_type == t, ESocialEvent.period == per,
            ESocialEvent.environment == cfg.environment,
            ESocialEvent.status.in_([ESocialStatus.PENDENTE, ESocialStatus.ENVIADO, ESocialStatus.ACEITO]))))
    data = {"indApuracao": ind, "perApur": per, "evtRemun": has("S-1200"), "evtPgtos": has("S-1210") if ind == 1 else False}
    return _store(db, company, user, "S-1299", f"S-1299:{per}", f"Fechamento dos eventos periódicos ({per})", data, period=per)


def pending_suggestions(db: Session, company: Company) -> list[dict]:
    """O que ainda falta gerar (eventos não periódicos), a partir do cadastro e da folha."""
    cfg = config_for(db, company)
    refs = set(db.scalars(select(ESocialEvent.reference).where(
        ESocialEvent.company_id == company.id, ESocialEvent.environment == cfg.environment,
        ESocialEvent.status != ESocialStatus.SUBSTITUIDO)))
    out = []
    if "S-1000" not in refs:
        out.append({"tipo": "TABELAS", "descricao": "Empregador, estabelecimento, lotação e rubricas (S-1000, S-1005, S-1020, S-1010)"})
    for e in db.scalars(select(Employee).where(Employee.company_id == company.id).order_by(Employee.name)):
        if e.kind != WorkerKind.EMPREGADO:
            continue
        if f"S-2200:emp:{e.id}" not in refs:
            out.append({"tipo": "S-2200", "id": e.id, "descricao": f"Admissão de {e.name}", "pendencias": employee_problems(e, cfg)})
        for h in db.scalars(select(EmployeeEvent).where(EmployeeEvent.employee_id == e.id,
                                                        EmployeeEvent.kind.in_(["SALARIO", "CARGO", "AFASTAMENTO", "RETORNO"]))
                            .order_by(EmployeeEvent.date, EmployeeEvent.id)):
            t = "S-2206" if h.kind in ("SALARIO", "CARGO") else "S-2230"
            if f"{t}:hist:{h.id}" not in refs:
                out.append({"tipo": t, "id": h.id, "descricao": f"{h.description} ({e.name}, {h.date:%d/%m/%Y})"})
    for run in db.scalars(select(PayrollRun).where(PayrollRun.company_id == company.id, PayrollRun.kind == RunKind.RESCISAO,
                                                   PayrollRun.status == RunStatus.FECHADA)):
        if f"S-2299:emp:{run.params['employee_id']}" not in refs:
            e = db.get(Employee, run.params["employee_id"])
            out.append({"tipo": "S-2299", "id": run.id, "descricao": f"Desligamento de {e.name}"})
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
