"""Importação do que já existe no eSocial: busca (consulta de identificadores + download) e aplicação no sistema.

Busca: com o certificado do empregador/procurador, pelos serviços oficiais de consulta e download. A consulta e o
download não alteram nada no eSocial. Também é possível importar arquivos XML exportados por outro sistema de folha.

Aplicação: cria/atualiza configuração, rubricas, funcionários e histórico, e registra cada evento importado como já
transmitido (para o sistema não gerá-lo de novo). Folhas enviadas (S-1200/S-1210) ficam como histórico somente leitura.
"""
from __future__ import annotations

import io
import re
import threading
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.esocial import download as D
from app.esocial import eventos as E
from app.esocial.rubricas import ID_TABELA, RUBRICAS
from app.models import (
    BankTransaction,
    Certificate,
    CertificateUse,
    Company,
    ContractType,
    Dependent,
    DependentRelation,
    Employee,
    EmployeeEvent,
    EmployeeStatus,
    ESocialDownload,
    ESocialEvent,
    ESocialImportJob,
    ESocialStatus,
    Party,
    PayrollSettings,
    User,
    WorkerKind,
)
from app.security import blind_index
from app.services import certificates as certs
from app.services import esocial as es
from app.services.common import DomainError, audit, only_digits, valid_cnpj, valid_cpf
from app.services.employees import add_event

ORDEM = ["S-1000", "S-1005", "S-1020", "S-1010", "S-2200", "S-2300", "S-2206", "S-2230", "S-2299", "S-2399", "S-1200", "S-1210",
         "S-1299"]
PERIODICOS = ("S-1200", "S-1210")
SUCESSO = {"200", "201", "202"}
DEP = {"01": DependentRelation.CONJUGE, "02": DependentRelation.COMPANHEIRO, "03": DependentRelation.FILHO,
       "09": DependentRelation.PAI_MAE}
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_UNZIPPED = 300 * 1024 * 1024
MAX_FILES = 20000


class LimitReached(Exception):
    pass


def _now() -> datetime:
    return _brt_now().astimezone(timezone.utc)


# ------------------------------------------------------------------ armazenamento

def store(db: Session, company: Company, user: User | None, environment: int, source: str, event_id: str, xml: str,
          receipt: str | None) -> ESocialDownload | None:
    """Guarda um evento baixado/lido (uma vez por Id). Devolve None se já existia."""
    if db.scalar(select(ESocialDownload.id).where(ESocialDownload.company_id == company.id,
                                                  ESocialDownload.event_id == event_id)):
        return None
    try:
        info = D.read_event(xml)
    except Exception as ex:  # noqa: BLE001 - evento ilegível fica registrado com o erro
        info = {"tipo": "?", "erro": str(ex)[:200]}
    tipo = info.get("tipo", "?")
    status, msg = "BAIXADO", None
    if tipo not in D.IMPORTAVEIS:
        status, msg = "IGNORADO", f"O sistema não importa o evento {tipo}."
    elif info.get("exclusao"):
        status, msg = "IGNORADO", "Evento de exclusão de tabela: não importado."
    elif "erro" in info:
        status, msg = "ERRO", info["erro"]
    elif info.get("empregador") and not company.cnpj.startswith(info["empregador"][:8]):
        status, msg = "IGNORADO", f"Evento de outro empregador (CNPJ raiz {info['empregador'][:8]})."
    resumo = {k: (v.isoformat() if isinstance(v, date) else str(v) if isinstance(v, Decimal) else v)
              for k, v in info.items() if k in ("cpf", "nome", "periodo", "matricula", "cod", "tabela", "descricao")}
    if resumo.get("cpf"):
        resumo["cpf"] = resumo["cpf"][:3] + "*****" + resumo["cpf"][-3:]  # o CPF completo fica só no XML
    dl = ESocialDownload(company_id=company.id, environment=environment, source=source, event_type=tipo[:6], event_id=event_id[:40],
                         receipt=(receipt or None) and receipt[:40], xml=xml, status=status, message=msg, data=resumo,
                         created_by=user.id if user else None)
    db.add(dl)
    db.flush()
    return dl


def read_files(db: Session, company: Company, user: User, files: list[tuple[str, bytes]]) -> dict:
    """Importa arquivos .xml (um ou vários eventos) ou .zip com XMLs."""
    cfg = es.config_for(db, company)
    found = new = 0
    errors: list[str] = []

    def one(name: str, data: bytes):
        nonlocal found, new
        try:
            evs = D.split_file(data)
        except ValueError as ex:
            errors.append(f"{name}: {ex}")
            return
        if not evs:
            errors.append(f"{name}: nenhum evento do eSocial encontrado.")
        for ev in evs:
            found += 1
            amb = D.txt(D.parse_soap(ev["xml"]), "tpAmb") if ev["xml"] else None
            if store(db, company, user, int(amb) if amb in ("1", "2") else 1, "ARQUIVO", ev["id"], ev["xml"], ev["recibo"]):
                new += 1

    for name, data in files:
        if name.lower().endswith(".zip"):
            if len(data) > MAX_ZIP_BYTES:
                raise DomainError(f"{name}: arquivo .zip maior que 50 MB.")
            try:
                zf = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile:
                errors.append(f"{name}: .zip inválido.")
                continue
            infos = [i for i in zf.infolist() if i.filename.lower().endswith(".xml") and not i.is_dir()]
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNZIPPED:
                raise DomainError(f"{name}: conteúdo grande demais para importar de uma vez.")
            for i in infos:
                one(f"{name}/{i.filename}", zf.read(i))
        else:
            one(name, data)
    audit(db, user, "esocial.importar_arquivos", "company", company.id, company_id=company.id,
          after={"arquivos": len(files), "eventos": found, "novos": new})
    return {"eventos": found, "novos": new, "erros": errors[:50], "ambiente_config": cfg.environment}


# ------------------------------------------------------------------ busca no eSocial
#
# Regras do serviço (Manual de Orientação do Desenvolvedor do eSocial, seções 7.7.7 e 7.8.7):
#  - não aceita consultas nem downloads entre os dias 1 e 7 de cada mês;
#  - cada empregador tem no máximo 10 acessos por dia, somando consultas de identificadores e downloads;
#  - uma solicitação por vez por empregador; cada consulta devolve até 50 identificadores e cada download até 50 eventos;
#  - a data final das consultas deve ser pelo menos uma hora antes do momento atual.
# Por isso a busca é feita em etapas: usa os acessos do dia, pausa e continua sozinha no próximo dia permitido.

BRT = timezone(timedelta(hours=-3))  # horário de Brasília (sem horário de verão desde 2019)
ULTIMO_DIA_BLOQUEADO = 7


class Pause(Exception):
    """Interrompe a busca até `until` (horário de Brasília), mantendo a fila para continuar depois."""

    def __init__(self, until: datetime, reason: str):
        super().__init__(reason)
        self.until, self.reason = until, reason


def _brt_now() -> datetime:
    return datetime.now(BRT)


def _next_allowed_day(now: datetime) -> datetime:
    """Primeiro instante em que o serviço de download volta a aceitar solicitações."""
    if now.day <= ULTIMO_DIA_BLOQUEADO:
        return now.replace(day=ULTIMO_DIA_BLOQUEADO + 1, hour=0, minute=5, second=0, microsecond=0)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    if tomorrow.day <= ULTIMO_DIA_BLOQUEADO:
        return tomorrow.replace(day=ULTIMO_DIA_BLOQUEADO + 1)
    return tomorrow


def calls_today(db: Session, company_id: int, now: datetime | None = None) -> int:
    """Acessos aos serviços de consulta/download já feitos hoje (dia de Brasília) para esta empresa."""
    now = now or _brt_now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(select(func.count(CertificateUse.id)).where(
        CertificateUse.company_id == company_id, CertificateUse.action == "consulta",
        CertificateUse.created_at >= start.astimezone(timezone.utc),
        or_(CertificateUse.detail.like("ConsultarIdentificadores%"), CertificateUse.detail.like("SolicitarDownload%")))) or 0


def _fmt(dt: datetime) -> str:
    return dt.astimezone(BRT).strftime("%d/%m/%Y às %H:%M")


class Fetcher:
    def __init__(self, db: Session, company: Company, user: User | None, environment: int, job: ESocialImportJob):
        self.db, self.company, self.user, self.env, self.job = db, company, user, environment, job
        cfg = es.config_for(db, company)
        cert = db.get(Certificate, cfg.certificate_id) if cfg.certificate_id else None
        if cert is None:
            raise DomainError("Escolha o certificado digital na configuração do eSocial antes de buscar.")
        self.cert = cert
        self.signer = certs.signer_for(cert)
        self.emp = es.employer(company)
        self.calls = 0
        self.limit = get_settings().esocial_download_daily_limit

    def log(self, msg: str, progress: str | None = None) -> None:
        self.job.log = [*(self.job.log or []), {"em": _now().isoformat(timespec="seconds"), "msg": msg[:400]}][-300:]
        if progress:
            self.job.progress = progress[:300]
        self.db.commit()

    def ensure_budget(self) -> None:
        now = _brt_now()
        if now.day <= ULTIMO_DIA_BLOQUEADO:
            raise Pause(_next_allowed_day(now), "O eSocial não aceita consultas nem downloads entre os dias 1 e 7 de cada mês.")
        if calls_today(self.db, self.company.id, now) >= self.limit:
            raise Pause(_next_allowed_day(now), f"Os {self.limit} acessos do dia permitidos pelo eSocial já foram usados.")

    def call(self, op: str, request: bytes, url_key: str):
        self.ensure_budget()
        signed = self.signer.sign(request)
        errs = D.validate_request(op, signed)
        if errs:
            raise DomainError("Requisição fora do leiaute oficial: " + "; ".join(errs[:2]))
        ns, param, _ = D.OPERACOES[op]
        body = es._soap(signed, ns, op, param)
        self.calls += 1
        try:
            res = self.signer.post(D.URLS[self.env][url_key], body,
                                   {"Content-Type": "text/xml;charset=UTF-8", "SOAPAction": f'"{D.action(op)}"'},
                                   get_settings().esocial_ca_bundle or None)
        except DomainError:
            raise
        except Exception as ex:  # noqa: BLE001
            certs.log_use(self.db, self.cert, self.user, "consulta", f"{op}: falha de conexão", company_id=self.company.id,
                          success=False, at=_now())
            raise DomainError(f"Falha de conexão com o eSocial ({type(ex).__name__}).")
        certs.log_use(self.db, self.cert, self.user, "consulta", op, company_id=self.company.id, success=res.status == 200,
                      at=_now())
        self.db.flush()
        root = D.parse_soap(res.body)
        if root is None:
            raise DomainError(f"Resposta inesperada do eSocial (HTTP {res.status}).")
        fault = D.txt(root, "faultstring")
        if fault:
            raise DomainError(f"O eSocial recusou a solicitação: {fault[:300]}")
        return root

    def check(self, res: dict, what: str) -> bool:
        """True se a resposta trouxe dados. Pausa ou interrompe conforme o código de retorno do eSocial."""
        code, msg = res["codigo"], res.get("mensagem") or "sem descrição"
        if code in SUCESSO or res.get("eventos") or res.get("arquivos"):
            return True
        low = msg.lower()
        now = _brt_now()
        if code == "403" or "dias" in low and "do mês" in low:
            raise Pause(_next_allowed_day(now), f"O eSocial respondeu: {msg}")
        if code == "405" or "limite" in low or "excedid" in low or "esgotado" in low:
            raise Pause(_next_allowed_day(now), f"O eSocial respondeu: {msg}")
        if code == "404":  # outra solicitação deste empregador ainda em andamento
            raise Pause(now + timedelta(minutes=30), f"O eSocial respondeu: {msg}")
        if code == "406":  # nada encontrado com os filtros
            return False
        if code == "410":
            raise WindowTooLong(msg)
        self.log(f"{what}: {code} - {msg}")
        return False


class WindowTooLong(Exception):
    pass


def _months(ini: str, fim: str) -> list[str]:
    y, m = map(int, ini.split("-"))
    y2, m2 = map(int, fim.split("-"))
    out = []
    while (y, m) <= (y2, m2):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _cpfs_from_downloads(db: Session, company_id: int) -> set[str]:
    out = set()
    for xml in db.scalars(select(ESocialDownload.xml).where(ESocialDownload.company_id == company_id,
                                                            ESocialDownload.event_type.in_(
                                                                ["S-1200", "S-1210", "S-2200", "S-2206", "S-2300"]))):
        try:
            cpf = D.read_event(xml).get("cpf")
        except Exception:  # noqa: BLE001
            continue
        if cpf and valid_cpf(cpf):
            out.add(cpf)
    return out


def known_cpfs(db: Session, company: Company, extra: list[str] | None = None) -> set[str]:
    """CPFs que a busca consulta sem perguntar: os informados, os funcionários cadastrados e os de eventos já baixados."""
    cpfs = {c for c in (extra or []) if valid_cpf(c)}
    cpfs |= {e.cpf for e in db.scalars(select(Employee).where(Employee.company_id == company.id)) if e.cpf}
    cpfs |= _cpfs_from_downloads(db, company.id)
    return cpfs


_CPF_IN_TEXT = re.compile(r"([A-ZÀ-Ý][A-ZÀ-Ý .'&-]{2,80}?)\s*-\s*(\d{3}\.\d{3}\.\d{3}-\d{2})", re.IGNORECASE)


def cpf_suggestions(db: Session, company: Company) -> list[dict]:
    """CPFs que o sistema já conhece e que podem ser de sócios ou funcionários, para o usuário escolher quais consultar
    (cada CPF consultado gasta acessos do dia, então nada entra sem ser marcado)."""
    known = known_cpfs(db, company)
    found: dict[str, dict] = {}

    def add(cpf, nome, origem, pagos=0):
        cpf = only_digits(cpf or "")
        if len(cpf) != 11 or not valid_cpf(cpf) or cpf in known:
            return
        it = found.setdefault(cpf, {"cpf": cpf, "nome": (nome or "").strip()[:120] or None, "origens": [], "pagamentos": 0,
                                    "ocorrencias": 0})
        if origem not in it["origens"]:
            it["origens"].append(origem)
        it["nome"] = it["nome"] or ((nome or "").strip()[:120] or None)
        it["pagamentos"] += pagos
        it["ocorrencias"] += 1

    if company.responsavel_cpf:
        add(company.responsavel_cpf, company.responsavel_nome, "responsável pela empresa")
    for doc, nome in db.execute(select(Party.document, Party.name).where(Party.company_id == company.id,
                                                                       func.length(Party.document) == 11)):
        add(doc, nome, "clientes e fornecedores")
    for desc, amount in db.execute(select(BankTransaction.description, BankTransaction.amount).where(
            BankTransaction.company_id == company.id, BankTransaction.description.op("~")(r"\d{3}\.\d{3}\.\d{3}-\d{2}"))):
        for nome, cpf in _CPF_IN_TEXT.findall(desc or ""):
            nome = nome.split(" - ")[-1]  # "Transf Pix enviada - FULANO" -> "FULANO"
            add(cpf, nome, "extrato bancário", 1 if amount < 0 else 0)
    out = sorted(found.values(), key=lambda x: (-x["pagamentos"], -x["ocorrencias"], x["nome"] or ""))
    return out[:30]


def _windows(p: dict) -> list[str]:
    """Meses (data de recebimento no eSocial) consultados, do mais recente para o mais antigo. O eSocial aceita no máximo
    31 dias por consulta (código 410); começar pelos recentes faz a última folha de cada um chegar já no primeiro dia.
    A folha de um mês é enviada até o dia 15 do mês seguinte, por isso o mês depois do "até" também entra."""
    now = _brt_now() - timedelta(hours=1, minutes=5)
    y, m = map(int, p["fim"].split("-"))
    last = min(f"{y + (m == 12):04d}-{m % 12 + 1:02d}", now.strftime("%Y-%m"))
    return list(reversed(_months(p["inicio"], last))) if p["inicio"] <= last else []


def _plan(db: Session, company: Company, p: dict) -> list[dict]:
    """Fila de consultas, uma por acesso ao eSocial.
    - Tabelas: só o S-1000. S-1005, S-1010 e S-1020 o eSocial só aceita com a chave de cada item (código da rubrica,
      da lotação...), que o sistema não conhece; sem ela responde 402 e o acesso do dia se perde. Esses vêm pelos arquivos
      XML do sistema anterior. Se o S-1000 já foi baixado, não é consultado de novo.
    - Trabalhadores: o eSocial só lista eventos de trabalhador pelo CPF (a consulta do empregador recusa S-1200/S-1210).
      Uma consulta por CPF e por mês, dos meses recentes para os antigos."""
    steps: list[dict] = []
    if p.get("tabelas") and not db.scalar(select(ESocialDownload.id).where(
            ESocialDownload.company_id == company.id, ESocialDownload.event_type == "S-1000").limit(1)):
        steps.append({"t": "tabela", "tp": "S-1000"})
    if p.get("trabalhadores") or p.get("periodicos"):
        cpfs = sorted(known_cpfs(db, company, p.get("cpfs")))
        months = _windows(p)
        for mes in months:
            steps += [{"t": "trab", "cpf": cpf, "n": n, "de": len(cpfs), "mes": mes} for n, cpf in enumerate(cpfs, 1)]
    return steps


def _month_end(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1)


def _migrate_queue(fila: list[dict], p: dict) -> list[dict]:
    """Buscas pausadas antes desta versão: tira as consultas que o eSocial sempre recusa e passa os trabalhadores para
    consultas mensais."""
    out = []
    for st in fila:
        if st["t"] == "tabela" and st["tp"] != "S-1000" or st["t"] in ("descobrir", "cpfs"):
            continue
        if st["t"] == "trab" and "mes" not in st:
            for mes in _windows({**p, "inicio": max(p["inicio"], st["ini"][:7])}):
                out.append({"t": "trab", "cpf": st["cpf"], "n": st["n"], "de": st["de"], "mes": mes})
            continue
        out.append(st)
    trab = [x for x in out if x["t"] == "trab"]
    rest = [x for x in out if x["t"] != "trab"]
    return rest + sorted(trab, key=lambda x: x["mes"], reverse=True)


def _run_step(f: Fetcher, step: dict, fim_param: str, pending: dict) -> bool:
    """Executa uma consulta (uma página). Devolve True quando a etapa terminou."""
    if step["t"] == "tabela":
        f.log(f"Consultando a tabela {step['tp']}...", f"Consultando tabelas ({step['tp']})")
        start = datetime.fromisoformat(step["cursor"]) if step.get("cursor") else None
        res = D.parse_identificadores(f.call("ConsultarIdentificadoresEventosTabela",
                                             D.consulta_tabela(f.emp, step["tp"], start,
                                                               None if start is None else (_brt_now() - timedelta(hours=1, minutes=5)).replace(tzinfo=None)),
                                             "identificadores"))
        what = f"Tabela {step['tp']}"
    else:
        y, m = map(int, step["mes"].split("-"))
        limit = (_brt_now() - timedelta(hours=1, minutes=5)).replace(tzinfo=None, microsecond=0)
        a = datetime(y, m, 1)
        if a > limit:
            return True
        end = min(datetime.combine(_month_end(a.date()), datetime.max.time()).replace(microsecond=0), limit)
        start = datetime.fromisoformat(step["cursor"]) if step.get("cursor") else a
        f.log(f"Consultando os eventos do trabalhador {step['n']} de {step['de']} recebidos em {m:02d}/{y}...",
              f"Consultando trabalhadores ({step['n']}/{step['de']}, {m:02d}/{y})")
        res = D.parse_identificadores(f.call("ConsultarIdentificadoresEventosTrabalhador",
                                             D.consulta_trabalhador(f.emp, step["cpf"], start, end), "identificadores"))
        what = f"Trabalhador {step['n']} ({m:02d}/{y})"
    try:
        ok = f.check(res, what)
    except WindowTooLong as ex:  # não deveria acontecer com janelas de um mês
        f.log(f"{what}: {ex}")
        return True
    for e in res["eventos"] if ok else []:
        if e["id"]:
            pending[e["id"]] = e["recibo"]
    if ok and res["ultimo"] and res["total"] > len(res["eventos"]):
        nxt = res["ultimo"][:19]
        if nxt != step.get("cursor"):  # há mais de 50: próxima página a partir do último devolvido
            step["cursor"] = nxt
            return False
    return True


def _download(f: Fetcher, pending: dict) -> None:
    have = set(f.db.scalars(select(ESocialDownload.event_id).where(ESocialDownload.company_id == f.company.id,
                                                                   ESocialDownload.event_id.in_(list(pending)))))
    for i in have:
        pending.pop(i, None)
    chunk = list(pending)[:D.MAX_IDS_DOWNLOAD]
    if not chunk:
        return
    res = D.parse_download(f.call("SolicitarDownloadEventosPorId", D.download_por_id(f.emp, chunk), "download"))
    f.check(res, "Download")
    got = 0
    for a in res["arquivos"]:
        if a["xml"] and a["id"]:
            store(f.db, f.company, f.user, f.env, "ESOCIAL", a["id"], a["xml"], a["recibo"] or pending.get(a["id"]))
            got += 1
        elif a["mensagem"]:
            f.log(f"Download {a['id'] or ''}: {a['codigo']} - {a['mensagem']}")
    for i in chunk:  # pedidos uma vez; os que o eSocial não devolveu ficam registrados no log acima
        pending.pop(i, None)
    f.job.counts = {**(f.job.counts or {}), "baixados": (f.job.counts or {}).get("baixados", 0) + got}
    f.log(f"Baixados {got} evento(s); {len(pending)} na fila.", f"Baixando eventos ({len(pending)} na fila)")


def run_job(job_id: int) -> None:
    """Executa (ou continua) a busca em segundo plano, respeitando as regras de acesso do eSocial."""
    from app.db import get_db

    gen = get_db()
    db = next(gen)
    try:
        job = db.get(ESocialImportJob, job_id)
        company = db.get(Company, job.company_id)
        user = db.get(User, job.created_by) if job.created_by else None
        p = job.params
        st = dict(job.counts or {})
        if "fila" not in st:
            st["fila"], st["pendentes"] = _plan(db, company, p), {}
        else:
            st["fila"] = _migrate_queue(st["fila"], p)
        job.status, job.counts = "RODANDO", st
        db.commit()
        fila: list[dict] = st["fila"]
        pending: dict = st["pendentes"]

        def save():
            job.counts = {**(job.counts or {}), "fila": fila, "pendentes": pending}
            db.commit()

        try:
            f = Fetcher(db, company, user, p["ambiente"], job)
            while fila or pending:
                # Baixa o que foi encontrado antes de o acesso do dia acabar: assim o que já apareceu pode ser importado hoje.
                last_call = f.limit - calls_today(db, company.id) <= 1
                if pending and (len(pending) >= D.MAX_IDS_DOWNLOAD or not fila or last_call):
                    _download(f, pending)
                elif fila and _run_step(f, fila[0], p["fim"], pending):
                    fila.pop(0)
                save()
            job.status = "CONCLUIDA"
            job.progress = f"Concluída. {(job.counts or {}).get('baixados', 0)} evento(s) baixado(s) no total."
            if not (job.counts or {}).get("baixados") and (p.get("trabalhadores") or p.get("periodicos")):
                job.progress += " Nenhum evento de trabalhador encontrado para os CPFs e meses consultados."
            job.counts = {k: v for k, v in (job.counts or {}).items() if k not in ("fila", "pendentes", "retomar_em")}
            job.finished_at = _now()
        except Pause as ex:
            save()
            job.status = "PAUSADA"
            job.counts = {**(job.counts or {}), "retomar_em": ex.until.astimezone(timezone.utc).isoformat()}
            restante = len(fila) + (1 if pending else 0)
            job.progress = (f"{ex.reason} A busca continua sozinha a partir de {_fmt(ex.until)} "
                            f"(com o sistema aberto). Faltam {restante} etapa(s).")[:300]
            f_log = [*(job.log or []), {"em": _now().isoformat(timespec="seconds"), "msg": job.progress}]
            job.log = f_log[-300:]
        except DomainError as ex:
            save()
            job.status = "ERRO"
            job.progress = ex.message[:300]
            job.finished_at = _now()
        except Exception as ex:  # noqa: BLE001 - registra e encerra o trabalho sem derrubar o servidor
            db.rollback()
            job = db.get(ESocialImportJob, job_id)
            job.status = "ERRO"
            job.progress = f"Falha inesperada: {type(ex).__name__}"
            job.finished_at = _now()
        total = db.scalar(select(ESocialDownload.id).where(ESocialDownload.company_id == job.company_id).limit(1))
        job.counts = {**(job.counts or {}), "tem_eventos": bool(total)}
        db.commit()
    finally:
        gen.close()


def _launch(job_id: int) -> None:
    if get_settings().esocial_import_sync:
        run_job(job_id)
    else:
        threading.Thread(target=run_job, args=(job_id,), daemon=True, name=f"esocial-import-{job_id}").start()


def start_job(db: Session, company: Company, user: User, params: dict) -> ESocialImportJob:
    if db.scalar(select(ESocialImportJob.id).where(ESocialImportJob.company_id == company.id,
                                                   ESocialImportJob.status.in_(["RODANDO", "PAUSADA"]))):
        raise DomainError("Já há uma busca no eSocial em andamento ou aguardando para esta empresa. "
                          "Cancele-a antes de começar outra.", status_code=409)
    cfg = es.config_for(db, company)
    cert = db.get(Certificate, cfg.certificate_id) if cfg.certificate_id else None
    if cert is None:
        raise DomainError("Escolha o certificado digital na configuração do eSocial antes de buscar.")
    certs.signer_for(cert)  # valida certificado ativo e dentro da validade antes de começar
    if (params.get("trabalhadores") or params.get("periodicos")) and not known_cpfs(db, company, params.get("cpfs")):
        raise DomainError("O eSocial só entrega os eventos de sócios e funcionários consultando pelo CPF, e o sistema ainda "
                          "não conhece nenhum. Marque ou informe os CPFs de quem recebe pró-labore ou salário na empresa.")
    job = ESocialImportJob(company_id=company.id, status="RODANDO", params=params, progress="Iniciando...", log=[], counts={},
                           created_by=user.id)
    db.add(job)
    db.flush()
    audit(db, user, "esocial.buscar", "company", company.id, company_id=company.id,
          after={k: v for k, v in params.items() if k != "cpfs"} | {"cpfs": len(params.get("cpfs") or [])})
    db.commit()
    _launch(job.id)
    db.expire_all()
    return db.get(ESocialImportJob, job.id)


def cancel_job(db: Session, company: Company, user: User, job_id: int) -> ESocialImportJob:
    job = db.get(ESocialImportJob, job_id)
    if job is None or job.company_id != company.id:
        raise DomainError("Busca não encontrada.", status_code=404)
    if job.status != "PAUSADA":
        raise DomainError("Só uma busca aguardando o próximo dia pode ser cancelada.")
    job.status, job.finished_at = "CANCELADA", _now()
    job.progress = "Cancelada. O que já foi baixado continua guardado."
    job.counts = {k: v for k, v in (job.counts or {}).items() if k not in ("fila", "pendentes", "retomar_em")}
    audit(db, user, "esocial.buscar_cancelar", "company", company.id, company_id=company.id, after={"busca": job.id})
    db.commit()
    return job


def recover_interrupted_jobs() -> int:
    """Buscas que estavam rodando quando o sistema foi fechado continuam na próxima verificação."""
    from app.db import get_db

    gen = get_db()
    db = next(gen)
    try:
        rows = db.scalars(select(ESocialImportJob).where(ESocialImportJob.status == "RODANDO")).all()
        for j in rows:
            j.status = "PAUSADA"
            j.counts = {**(j.counts or {}), "retomar_em": _now().isoformat()}
            j.progress = "O sistema foi fechado durante a busca; ela continua em instantes."
        db.commit()
        return len(rows)
    finally:
        gen.close()


def resume_due_jobs() -> int:
    """Continua as buscas pausadas cuja hora chegou (chamado periodicamente pelo servidor)."""
    from app.db import get_db

    gen = get_db()
    db = next(gen)
    try:
        now = _now()
        due = [j.id for j in db.scalars(select(ESocialImportJob).where(ESocialImportJob.status == "PAUSADA"))
               if datetime.fromisoformat((j.counts or {}).get("retomar_em") or now.isoformat()) <= now]
    finally:
        gen.close()
    for job_id in due:
        run_job(job_id)  # um de cada vez: o eSocial não aceita solicitações paralelas do mesmo empregador
    return len(due)


# ------------------------------------------------------------------ aplicação no sistema

def _register(db: Session, company: Company, user: User, dl: ESocialDownload, reference: str, description: str,
              employee_id: int | None = None, period: str | None = None) -> None:
    """Marca o evento como já transmitido no eSocial, para o sistema não gerá-lo de novo."""
    if not dl.receipt:
        return  # arquivo sem recibo: não há prova de que foi aceito
    if db.scalar(select(ESocialEvent.id).where(ESocialEvent.event_id == dl.event_id)):
        return
    db.add(ESocialEvent(company_id=company.id, event_type=dl.event_type, event_id=dl.event_id, group=E.EVENTOS[dl.event_type][1],
                        reference=reference, description=f"Importado do eSocial: {description}"[:300], employee_id=employee_id,
                        period=period, environment=dl.environment, xml=dl.xml, signed=True, status=ESocialStatus.ACEITO,
                        errors=[], receipt=dl.receipt, created_by=user.id))


def _find_emp(db: Session, company: Company, cpf: str | None) -> Employee | None:
    if not cpf:
        return None
    rows = db.scalars(select(Employee).where(Employee.company_id == company.id, Employee.cpf_hash == blind_index(cpf))
                      .order_by(Employee.status == EmployeeStatus.DESLIGADO, Employee.id.desc())).all()
    return rows[0] if rows else None


def _monthly(valor: Decimal | None, und: str | None, hrs: Decimal | None) -> Decimal:
    if not valor:
        return Decimal("0")
    hrs = hrs or Decimal("44")
    factor = {"1": hrs * 5, "2": Decimal("30"), "3": Decimal(30) / 7, "4": Decimal("2"), "5": Decimal("1")}.get(und or "5")
    return (valor * factor).quantize(Decimal("0.01")) if factor else valor


def _esocial_fields(info: dict) -> dict:
    raw = {"sexo": info.get("sexo"), "raca_cor": info.get("raca_cor"), "est_civ": info.get("est_civ"),
           "grau_instr": info.get("grau_instr"), "pais_nascto": info.get("pais_nascto"), "pais_nac": info.get("pais_nac"),
           "telefone": info.get("telefone"), "tp_jornada": info.get("tp_jornada"), "dsc_jorn": info.get("dsc_jorn"),
           "cod_categ": info.get("cod_categ"), "cnpj_sindicato": info.get("cnpj_sindicato"), **(info.get("endereco") or {})}
    out = {}
    for k, v in raw.items():  # campo a campo: um valor fora do padrão não impede os demais
        try:
            out.update(es.clean_employee_data({k: v}))
        except DomainError:
            pass
    return out


def _registration(db: Session, company: Company, wanted: str | None, cpf: str) -> str:
    base = (wanted or cpf[-6:])[:30]
    reg, n = base, 1
    while db.scalar(select(Employee.id).where(Employee.company_id == company.id, Employee.registration == reg)):
        n += 1
        reg = f"{base[:26]}-{n}"
    return reg


def _fill_union(cfg, info: dict) -> None:
    """Sindicato e data-base da categoria vêm das admissões/alterações já enviadas, se a configuração não os tiver."""
    sind = only_digits(info.get("cnpj_sindicato"))
    if not cfg.cnpj_sindicato and sind and valid_cnpj(sind):
        cfg.cnpj_sindicato = sind
    base = info.get("data_base") or ""
    if not cfg.data_base and base.isdigit() and 1 <= int(base) <= 12:
        cfg.data_base = int(base)


def _apply_admission(db, company, user, dl, info) -> str:
    _fill_union(es.config_for(db, company), info)
    cpf = only_digits(info.get("cpf"))
    if not valid_cpf(cpf):
        raise DomainError("CPF do trabalhador inválido no evento.")
    emp = _find_emp(db, company, cpf)
    fields = _esocial_fields(info)
    if emp is None:
        if not info.get("admissao"):
            raise DomainError("Evento sem data de admissão.")
        categ = info.get("cod_categ") or ""
        ctype = ContractType.APRENDIZ if categ == "103" else (
            ContractType.DETERMINADO if info.get("tp_contr") in ("2", "3") else ContractType.INDETERMINADO)
        salary = _monthly(info.get("salario"), info.get("und_salario"), info.get("qtd_hrs_sem"))
        hrs = info.get("qtd_hrs_sem") or Decimal("44")
        emp = Employee(company_id=company.id, registration=_registration(db, company, info.get("matricula"), cpf),
                       kind=WorkerKind.EMPREGADO, name=(info.get("nome") or "Trabalhador sem nome no evento")[:200], cpf=cpf,
                       cpf_hash=blind_index(cpf), birth_date=info.get("nascimento"), email=(info.get("email") or None),
                       admission_date=info["admissao"], contract_type=ctype,
                       contract_end=info.get("dt_term") if ctype == ContractType.DETERMINADO else None,
                       job_title=(info.get("cargo") or "Cargo a conferir")[:120], cbo=only_digits(info.get("cbo"))[:6] or None,
                       salary=salary, weekly_hours=min(hrs, Decimal("44")) if hrs > 0 else Decimal("44"),
                       status=EmployeeStatus.ATIVO, esocial=fields,
                       notes=f"Importado do eSocial (recibo {dl.receipt or 'não informado'})."
                             + ("" if salary > 0 else " Salário não informado no evento: confira antes de calcular a folha."))
        db.add(emp)
        db.flush()
        add_event(db, emp, emp.admission_date, "ADMISSAO", f"Admissão como {emp.job_title} (importada do eSocial)",
                  {"salario": salary, "cargo": emp.job_title}, user)
        for dep in info.get("dependentes") or []:
            dcpf = only_digits(dep.get("cpf")) or None
            db.add(Dependent(employee_id=emp.id, name=(dep.get("nome") or "Dependente")[:200],
                             cpf=dcpf if dcpf and valid_cpf(dcpf) else None, birth_date=dep.get("nascimento"),
                             relation=DEP.get(dep.get("tp_dep") or "", DependentRelation.OUTRO), irrf=bool(dep.get("irrf")),
                             active=True))
        msg = f"Funcionário {emp.name} cadastrado."
    else:
        emp.esocial = {**fields, **(emp.esocial or {})}  # completa o que faltava; não sobrescreve o já cadastrado
        if not emp.birth_date and info.get("nascimento"):
            emp.birth_date = info["nascimento"]
        msg = f"Funcionário {emp.name} já existia: dados do eSocial completados."
    dl.employee_id = emp.id
    _register(db, company, user, dl, f"S-2200:emp:{emp.id}", f"admissão de {emp.name}", emp.id)
    return msg


def _apply_tsv(db, company, user, dl, info) -> str:
    """S-2300: sócios e diretores (categorias 721 a 723) viram cadastro de sócio; as demais categorias ficam registradas."""
    from app.services.payroll_import import SOCIO_CATEGS, link_worker
    cpf = only_digits(info.get("cpf"))
    if not valid_cpf(cpf):
        raise DomainError("CPF do trabalhador inválido no evento.")
    categ = info.get("cod_categ") or ""
    emp = _find_emp(db, company, cpf)
    if categ not in SOCIO_CATEGS:
        _register(db, company, user, dl, f"S-2300:cpf:{blind_index(cpf)[:16]}", f"início de trabalhador sem vínculo (categoria {categ})")
        return (f"Trabalhador sem vínculo da categoria {categ}: a folha do sistema calcula empregados e sócios; "
                "o evento fica registrado como já enviado.")
    if emp is None:
        if not info.get("inicio"):
            raise DomainError("Evento sem data de início.")
        sal = _monthly(info.get("salario"), info.get("und_salario"), None)
        emp = Employee(company_id=company.id, registration=_registration(db, company, info.get("matricula"), cpf),
                       kind=WorkerKind.SOCIO, name=(info.get("nome") or "Sócio sem nome no evento")[:200], cpf=cpf,
                       cpf_hash=blind_index(cpf), birth_date=info.get("nascimento"), email=info.get("email") or None,
                       admission_date=info["inicio"], contract_type=ContractType.NAO_SE_APLICA,
                       job_title=(info.get("cargo") or SOCIO_CATEGS[categ])[:120], cbo=only_digits(info.get("cbo"))[:6] or None,
                       salary=sal, weekly_hours=Decimal("44"), status=EmployeeStatus.ATIVO,
                       esocial={**_esocial_fields(info), "cod_categ": categ,
                                **({"tsv_matricula": info["matricula"]} if info.get("matricula") else {})},
                       notes=f"Importado do eSocial (S-2300, recibo {dl.receipt or 'não informado'})."
                             + ("" if sal > 0 else " Pró-labore preenchido pela folha importada, se houver: confira."))
        db.add(emp)
        db.flush()
        add_event(db, emp, emp.admission_date, "ADMISSAO", f"Início como {emp.job_title} (importado do eSocial)",
                  {"salario": sal, "cargo": emp.job_title}, user)
        msg = f"Sócio/diretor {emp.name} cadastrado."
    else:
        if emp.kind == WorkerKind.SOCIO and info.get("inicio") and "início estimado" in (emp.notes or "").lower():
            emp.admission_date = info["inicio"]  # a data do S-2300 substitui a estimada pela primeira folha
        if not emp.birth_date and info.get("nascimento"):
            emp.birth_date = info["nascimento"]
        emp.esocial = {**_esocial_fields(info), "cod_categ": categ, **(emp.esocial or {}),
                       **({"tsv_matricula": info["matricula"]} if info.get("matricula") else {})}
        msg = f"Sócio/diretor {emp.name} já existia: dados do eSocial completados."
    dl.employee_id = emp.id
    link_worker(db, company, emp)
    _register(db, company, user, dl, f"S-2300:emp:{emp.id}", f"início de {emp.name}", emp.id)
    return msg


def _need_emp(db, company, info) -> Employee:
    emp = _find_emp(db, company, only_digits(info.get("cpf")))
    if emp is None:
        raise DomainError("Trabalhador sem admissão (S-2200) no sistema: importe a admissão primeiro.")
    return emp


def _last_change(db, emp: Employee) -> date:
    v = db.scalar(select(EmployeeEvent.date).where(EmployeeEvent.employee_id == emp.id,
                                                   EmployeeEvent.kind.in_(["ADMISSAO", "SALARIO", "CARGO"]))
                  .order_by(EmployeeEvent.date.desc()).limit(1))
    return v or emp.admission_date


def apply_one(db: Session, company: Company, user: User, dl: ESocialDownload) -> str:
    cfg = es.config_for(db, company)
    info = D.read_event(dl.xml)
    t = info["tipo"]
    if t == "S-1000":
        cfg.class_trib = cfg.class_trib or info.get("class_trib")
        if info.get("ind_des_folha") in ("0", "1"):
            cfg.ind_des_folha = int(info["ind_des_folha"])
        if info.get("ind_opt_reg_eletron") in ("0", "1"):
            cfg.ind_opt_reg_eletron = int(info["ind_opt_reg_eletron"])
        cfg.start_period = cfg.start_period or info.get("ini_valid")
        _register(db, company, user, dl, "S-1000", "informações do empregador")
        return "Configuração do empregador atualizada."
    if t == "S-1005":
        nr = info.get("nr_insc") or ""
        if nr == company.cnpj:
            if not company.cnae_principal and info.get("cnae"):
                company.cnae_principal = info["cnae"][:7]
            ps = db.get(PayrollSettings, company.id)
            if ps and not ps.configured and info.get("rat"):
                ps.rat_pct = Decimal(info["rat"])
                if info.get("fap"):
                    ps.fap = Decimal(info["fap"])
        _register(db, company, user, dl, f"S-1005:{nr}", f"estabelecimento {nr}")
        return "Estabelecimento conferido."
    if t == "S-1020":
        cfg.fpas = cfg.fpas or info.get("fpas")
        cfg.cod_tercs = cfg.cod_tercs or info.get("cod_tercs")
        if info.get("cod") and not (cfg.data or {}).get("cod_lotacao"):
            cfg.data = {**(cfg.data or {}), "cod_lotacao": info["cod"]}
        _register(db, company, user, dl, f"S-1020:{info.get('cod')}", f"lotação {info.get('cod')}")
        return f"Lotação {info.get('cod')} registrada."
    if t == "S-1010":
        key = f"{info.get('tabela') or ''}|{info.get('cod')}"
        rub = dict((cfg.data or {}).get("rubricas") or {})
        rub[key] = {"descricao": info.get("descricao"), "natureza": info.get("natureza"), "tipo": info.get("tp"),
                    "cp": info.get("cp"), "irrf": info.get("irrf"), "fgts": info.get("fgts")}
        cfg.data = {**(cfg.data or {}), "rubricas": rub}
        ref = f"S-1010:{info.get('cod')}" if info.get("tabela") == ID_TABELA else f"S-1010:{info.get('tabela')}:{info.get('cod')}"
        _register(db, company, user, dl, ref, f"rubrica {info.get('cod')} {info.get('descricao') or ''}")
        return f"Rubrica {info.get('cod')} registrada."
    if t == "S-2200":
        return _apply_admission(db, company, user, dl, info)
    if t == "S-2206":
        emp = _need_emp(db, company, info)
        _fill_union(cfg, info)
        when = info.get("data") or date.today()
        sal = _monthly(info.get("salario"), info.get("und_salario"), info.get("qtd_hrs_sem")) if info.get("salario") else None
        kind = "SALARIO" if sal is not None and sal != emp.salary else "CARGO"
        desc = info.get("descricao") or "Alteração contratual (importada do eSocial)"
        newer = when >= _last_change(db, emp)
        h = add_event(db, emp, when, kind, desc[:500], {"de": emp.salary if kind == "SALARIO" else emp.job_title,
                                                        "para": sal if kind == "SALARIO" else (info.get("cargo") or emp.job_title),
                                                        "cbo": info.get("cbo")}, user)
        if newer:
            if sal:
                emp.salary = sal
            if info.get("cargo"):
                emp.job_title = info["cargo"][:120]
            if info.get("cbo"):
                emp.cbo = only_digits(info["cbo"])[:6]
        db.flush()
        dl.employee_id = emp.id
        _register(db, company, user, dl, f"S-2206:hist:{h.id}", f"alteração contratual de {emp.name}", emp.id)
        return f"Alteração contratual de {emp.name} registrada."
    if t == "S-2230":
        emp = _need_emp(db, company, info)
        if info.get("inicio"):
            h = add_event(db, emp, info["inicio"], "AFASTAMENTO", (info.get("observacao") or "Afastamento (importado do eSocial)")[:500],
                          {"cod_mot_afast": info.get("motivo")}, user)
            if emp.status != EmployeeStatus.DESLIGADO:
                emp.status = EmployeeStatus.AFASTADO
        elif info.get("fim"):
            h = add_event(db, emp, info["fim"], "RETORNO", "Retorno de afastamento (importado do eSocial)", {}, user)
            if emp.status == EmployeeStatus.AFASTADO:
                emp.status = EmployeeStatus.ATIVO
        else:
            raise DomainError("Afastamento sem data de início ou término.")
        db.flush()
        dl.employee_id = emp.id
        _register(db, company, user, dl, f"S-2230:hist:{h.id}", f"afastamento de {emp.name}", emp.id)
        return f"Afastamento de {emp.name} registrado."
    if t == "S-2299":
        emp = _need_emp(db, company, info)
        if not info.get("data"):
            raise DomainError("Desligamento sem data.")
        emp.termination_date, emp.status = info["data"], EmployeeStatus.DESLIGADO
        add_event(db, emp, info["data"], "DESLIGAMENTO", f"Desligamento (motivo {info.get('motivo')}, importado do eSocial)", {}, user)
        dl.employee_id = emp.id
        _register(db, company, user, dl, f"S-2299:emp:{emp.id}", f"desligamento de {emp.name}", emp.id)
        return f"Desligamento de {emp.name} registrado."
    if t == "S-2300":
        return _apply_tsv(db, company, user, dl, info)
    if t == "S-2399":
        emp = _need_emp(db, company, info)
        if not info.get("data"):
            raise DomainError("Término sem data.")
        emp.termination_date, emp.status = info["data"], EmployeeStatus.DESLIGADO
        add_event(db, emp, info["data"], "DESLIGAMENTO", "Término do trabalhador sem vínculo (importado do eSocial)", {}, user)
        dl.employee_id = emp.id
        _register(db, company, user, dl, f"S-2399:emp:{emp.id}", f"término de {emp.name}", emp.id)
        return f"Término de {emp.name} registrado."
    if t in ("S-1200", "S-1210"):
        emp = _find_emp(db, company, only_digits(info.get("cpf")))
        per = info.get("periodo")
        ref = f"{t}:{per}:emp:{emp.id}" if emp else f"{t}:{per}:cpf:{blind_index(only_digits(info.get('cpf')) or '-')[:16]}"
        dl.employee_id = emp.id if emp else None
        nome = emp.name if emp else (info.get("nome") or "trabalhador sem cadastro")
        _register(db, company, user, dl, ref, f"{'remuneração' if t == 'S-1200' else 'pagamentos'} de {nome} ({per})",
                  emp.id if emp else None, per)
        return f"{'Remuneração' if t == 'S-1200' else 'Pagamentos'} de {nome} ({per}) guardado(s) no histórico."
    if t == "S-1299":
        _register(db, company, user, dl, f"S-1299:{info.get('periodo')}", f"fechamento {info.get('periodo')}", period=info.get("periodo"))
        return f"Fechamento de {info.get('periodo')} registrado."
    raise DomainError(f"O sistema não importa o evento {t}.")


def _sort_key(dl: ESocialDownload, info_cache: dict) -> tuple:
    info = info_cache.get(dl.id) or {}
    when = info.get("admissao") or info.get("data") or info.get("inicio") or info.get("fim")
    return (ORDEM.index(dl.event_type) if dl.event_type in ORDEM else 99, str(when or info.get("periodo") or ""), dl.id)


def apply(db: Session, company: Company, user: User) -> dict:
    # Eventos baixados antes de o sistema saber importá-los (ex.: S-2300) voltam para a fila.
    for dl in db.scalars(select(ESocialDownload).where(ESocialDownload.company_id == company.id,
                                                       ESocialDownload.status == "IGNORADO",
                                                       ESocialDownload.event_type.in_(list(D.IMPORTAVEIS)),
                                                       ESocialDownload.message.like("O sistema não importa%"))):
        dl.status, dl.message = "BAIXADO", None
    rows = db.scalars(select(ESocialDownload).where(ESocialDownload.company_id == company.id,
                                                    ESocialDownload.status.in_(["BAIXADO", "ERRO"]))).all()
    cache = {}
    for dl in rows:
        try:
            cache[dl.id] = D.read_event(dl.xml)
        except Exception:  # noqa: BLE001
            cache[dl.id] = {}
    counts = defaultdict(int)
    for dl in sorted(rows, key=lambda x: _sort_key(x, cache)):
        sp = db.begin_nested()
        try:
            dl.message = apply_one(db, company, user, dl)[:500]
            dl.status, dl.applied_at = "IMPORTADO", _now()
            sp.commit()
            counts["importados"] += 1
        except Exception as ex:  # noqa: BLE001 - um evento com problema não impede os demais
            sp.rollback()
            dl.status = "ERRO"
            dl.message = (ex.message if isinstance(ex, DomainError) else f"{type(ex).__name__}: {ex}")[:500]
            counts["erros"] += 1
    from app.services.payroll_import import complete_registrations
    sp = db.begin_nested()
    try:
        cad = complete_registrations(db, company, user)
        sp.commit()
    except Exception as ex:  # noqa: BLE001 - a importação vale mesmo se o aproveitamento dos cadastros falhar
        sp.rollback()
        cad = {"avisos": [f"Cadastros pelas folhas importadas não concluídos: {ex}"]}
    audit(db, user, "esocial.importar", "company", company.id, company_id=company.id, after=dict(counts))
    return {**dict(counts), "cadastros": cad}


# ------------------------------------------------------------------ histórico de folhas importadas

def rubric_label(cfg, tabela: str | None, codigo: str | None) -> tuple[str, str | None]:
    imported = ((cfg.data or {}).get("rubricas") or {}).get(f"{tabela or ''}|{codigo}")
    if imported:
        return imported.get("descricao") or codigo, imported.get("tipo")
    if tabela == ID_TABELA and codigo in RUBRICAS:
        r = RUBRICAS[codigo]
        return r.descricao, str(r.tipo)
    return f"Rubrica {codigo}", None


def payroll_history(db: Session, company: Company, period: str | None) -> dict:
    cfg = es.config_for(db, company)
    rows = db.scalars(select(ESocialDownload).where(ESocialDownload.company_id == company.id,
                                                    ESocialDownload.event_type.in_(["S-1200", "S-1210"]),
                                                    ESocialDownload.status == "IMPORTADO")).all()
    periods = sorted({(r.data or {}).get("periodo") for r in rows if (r.data or {}).get("periodo")}, reverse=True)
    period = period or (periods[0] if periods else None)
    workers: dict[str, dict] = {}
    for r in rows:
        if (r.data or {}).get("periodo") != period:
            continue
        info = D.read_event(r.xml)
        emp = db.get(Employee, r.employee_id) if r.employee_id else None
        key = info.get("cpf") or r.event_id
        w = workers.setdefault(key, {"nome": emp.name if emp else (info.get("nome") or "Trabalhador sem cadastro no sistema"),
                                     "cpf": (key[:3] + ".***.***-" + key[-2:]) if len(key) == 11 else None,
                                     "funcionario_id": emp.id if emp else None, "demonstrativos": [], "pagamentos": [],
                                     "proventos": Decimal("0"), "descontos": Decimal("0"),
                                     "sem_classificacao": Decimal("0"), "categoria": None})
        if info["tipo"] == "S-1200":
            for dm in info.get("demonstrativos") or []:
                itens = []
                for it in dm["itens"]:
                    label, tp = rubric_label(cfg, it.get("tabela"), it.get("codigo"))
                    v = D.dec(it.get("valor")) or Decimal("0")
                    itens.append({"codigo": it.get("codigo"), "descricao": label, "tipo": tp, "quantidade": it.get("qtd"), "valor": v})
                    if tp == "1":
                        w["proventos"] += v
                    elif tp == "2":
                        w["descontos"] += v
                    elif tp is None:
                        w["sem_classificacao"] += v
                w["categoria"] = w["categoria"] or dm.get("categoria")
                w["demonstrativos"].append({"id": dm.get("id"), "itens": itens, "recibo": r.receipt})
        else:
            w["pagamentos"] += [{**p, "liquido": D.dec(p.get("liquido"))} for p in info.get("pagamentos") or []]
    return {"periodos": periods, "periodo": period, "trabalhadores": sorted(workers.values(), key=lambda x: x["nome"])}
