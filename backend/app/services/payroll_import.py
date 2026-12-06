"""Aproveitamento da folha importada do eSocial (S-1200 e S-2300).

- Cadastros: sócios e diretores (categorias 721, 722 e 723) que aparecem nas folhas importadas e ainda não estão no
  sistema são cadastrados com o nome, a data de nascimento e o pró-labore informados no eSocial. Empregados só são
  cadastrados pela admissão (S-2200), que traz o contrato; quem falta é listado para importação.
- Repetição da folha: os lançamentos do mês anterior (horas extras, faltas, vale-transporte, adiantamento e demais
  rubricas) viram os lançamentos do novo cálculo. Salário, pró-labore, INSS, IRRF, férias e 13º são recalculados.
- Fator R: remuneração e FGTS de cada competência, para os meses em que a folha não foi calculada no sistema.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.esocial import download as D
from app.esocial.rubricas import ID_TABELA, RUBRICAS
from app.models import (
    Company,
    ContractType,
    Employee,
    EmployeeStatus,
    ESocialDownload,
    ESocialEvent,
    User,
    WorkerKind,
)
from app.security import blind_index
from app.services.common import audit, only_digits, valid_cpf

ZERO = Decimal("0")
SOCIO_CATEGS = {"721": "Diretor não empregado (com FGTS)", "722": "Diretor não empregado (sem FGTS)",
                "723": "Sócio / empresário"}
PRO_LABORE = {"3505", "3506", "3508"}  # retiradas (pró-labore) de diretores e sócios
CP_BASE = {"11", "12", "13", "14", "15", "16", "21", "22", "25", "26"}  # codIncCP que formam base de contribuição
IRRF_BASE = {"11", "12", "13", "14", "15"}
FGTS_BASE = {"11", "12", "21"}
# Calculados pelo próprio sistema em cada cálculo: não são repetidos como lançamento.
CALCULADAS = {"1000", "1002", "9201", "9203", "9205", "9213", "9214", "1016", "1017", "1019", "1020", "1021", "1022",
              "1023", "1024", "9208", "9209"} | PRO_LABORE


def rubric_meta(cfg, tabela: str | None, codigo: str | None) -> dict:
    imported = ((cfg.data or {}).get("rubricas") or {}).get(f"{tabela or ''}|{codigo}")
    if imported:
        return imported
    if tabela == ID_TABELA and codigo in RUBRICAS:
        r = RUBRICAS[codigo]
        return {"descricao": r.descricao, "natureza": r.natureza, "tipo": str(r.tipo), "cp": r.cp, "irrf": r.irrf,
                "fgts": r.fgts}
    return {}


def remunerations(db: Session, company: Company) -> dict[tuple[str, str], dict]:
    """S-1200 importados, um por (CPF, período): vale a versão mais recente (retificadora)."""
    rows = db.scalars(select(ESocialDownload).where(ESocialDownload.company_id == company.id,
                                                    ESocialDownload.event_type == "S-1200",
                                                    ESocialDownload.status == "IMPORTADO")).all()
    out: dict[tuple[str, str], tuple] = {}
    for r in rows:
        try:
            info = D.read_event(r.xml)
        except Exception:  # noqa: BLE001
            continue
        cpf, per = only_digits(info.get("cpf")), info.get("periodo") or ""
        if not cpf or not per:
            continue
        key = (r.event_id[17:], r.id)  # Id do evento: ID + inscrição (15) + AAAAMMDDHHMMSS + sequencial
        if (cpf, per) not in out or out[(cpf, per)][0] < key:
            out[(cpf, per)] = (key, info, r)
    return {k: {**v[1], "_download": v[2]} for k, v in out.items()}


def _items(cfg, info: dict):
    for dm in info.get("demonstrativos") or []:
        for it in dm.get("itens") or []:
            meta = rubric_meta(cfg, it.get("tabela"), it.get("codigo"))
            yield dm, it, meta, D.dec(it.get("valor")) or ZERO


def summarize(cfg, info: dict) -> dict:
    """Remuneração (base do INSS), base do FGTS, pró-labore, salário e categoria de um S-1200."""
    rem = fgts_base = pro_labore = salario = ZERO
    categ = None
    cbo = None
    for dm, it, meta, v in _items(cfg, info):
        categ = categ or dm.get("categoria")
        cbo = cbo or dm.get("cbo")
        sign = Decimal(1) if meta.get("tipo") == "1" else Decimal(-1) if meta.get("tipo") == "2" else ZERO
        if meta.get("cp") in CP_BASE:
            rem += sign * v
        if meta.get("fgts") in FGTS_BASE:
            fgts_base += sign * v
        if meta.get("tipo") == "1" and meta.get("natureza") in PRO_LABORE:
            pro_labore += v
        if meta.get("tipo") == "1" and meta.get("natureza") == "1000":
            salario += v
    rate = Decimal("2") if categ == "103" else Decimal("8")
    fgts = (max(fgts_base, ZERO) * rate / 100).quantize(Decimal("0.01")) if categ not in ("722", "723") else ZERO
    return {"remuneracao": max(rem, ZERO), "fgts": fgts, "pro_labore": pro_labore, "salario": salario, "categoria": categ,
            "cbo": cbo}


def monthly_totals(db: Session, company: Company) -> dict[str, dict]:
    """Por competência (AAAA-MM): remuneração e FGTS estimado das folhas importadas."""
    from app.services import esocial as es
    cfg = es.config_for(db, company)
    out: dict[str, dict] = defaultdict(lambda: {"remuneracao": ZERO, "fgts": ZERO, "trabalhadores": 0})
    for (cpf, per), info in remunerations(db, company).items():
        if len(per) != 7:  # S-1200 anual (13º salário) tem período AAAA
            continue
        s = summarize(cfg, info)
        o = out[per]
        o["remuneracao"] += s["remuneracao"]
        o["fgts"] += s["fgts"]
        o["trabalhadores"] += 1
    return dict(out)


# ------------------------------------------------------------------ cadastros

def _registration(db: Session, company: Company, wanted: str | None, cpf: str) -> str:
    base = (wanted or cpf[-6:])[:30]
    reg, n = base, 1
    while db.scalar(select(Employee.id).where(Employee.company_id == company.id, Employee.registration == reg)):
        n += 1
        reg = f"{base[:26]}-{n}"
    return reg


def link_worker(db: Session, company: Company, emp: Employee) -> int:
    """Liga ao cadastro as folhas e pagamentos importados antes de o trabalhador existir no sistema."""
    from app.services.esocial_import import _find_emp
    n = 0
    bi = blind_index(emp.cpf)
    for dl in db.scalars(select(ESocialDownload).where(ESocialDownload.company_id == company.id,
                                                       ESocialDownload.employee_id.is_(None),
                                                       ESocialDownload.event_type.in_(["S-1200", "S-1210", "S-2300", "S-2399"]))):
        try:
            info = D.read_event(dl.xml)
        except Exception:  # noqa: BLE001
            continue
        cpf = only_digits(info.get("cpf"))
        if not cpf or blind_index(cpf) != bi or _find_emp(db, company, cpf) is not emp:
            continue
        dl.employee_id = emp.id
        n += 1
        ev = db.scalar(select(ESocialEvent).where(ESocialEvent.company_id == company.id, ESocialEvent.event_id == dl.event_id))
        if ev is not None and ev.employee_id is None:
            ev.employee_id = emp.id
            new_ref = ev.reference.replace(f":cpf:{bi[:16]}", f":emp:{emp.id}")
            taken = db.scalar(select(ESocialEvent.id).where(ESocialEvent.company_id == company.id,
                                                            ESocialEvent.reference == new_ref, ESocialEvent.id != ev.id))
            if not taken:
                ev.reference = new_ref
    return n


def complete_registrations(db: Session, company: Company, user: User | None) -> dict:
    """Cadastra sócios/diretores e completa cadastros existentes a partir das folhas importadas."""
    from app.services import esocial as es
    from app.services.employees import add_event
    from app.services.esocial_import import _find_emp
    cfg = es.config_for(db, company)
    by_cpf: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for (cpf, per), info in remunerations(db, company).items():
        if len(per) == 7:
            by_cpf[cpf].append((per, info))
    res = {"socios_cadastrados": 0, "cadastros_completados": 0, "folhas_vinculadas": 0, "faltam_admissoes": 0, "avisos": []}
    for cpf, items in sorted(by_cpf.items()):
        if not valid_cpf(cpf):
            continue
        items.sort(key=lambda x: x[0])
        sums = [(per, summarize(cfg, info), info) for per, info in items]
        last_per, last, last_info = sums[-1]
        categs = {s["categoria"] for _, s, _ in sums if s["categoria"]}
        nome = next((i.get("nome") for _, _, i in reversed(sums) if i.get("nome")), None)
        nasc = next((i.get("nascimento") for _, _, i in reversed(sums) if i.get("nascimento")), None)
        cbo = next((only_digits(s["cbo"])[:6] for _, s, _ in reversed(sums) if s["cbo"]), None)
        emp = _find_emp(db, company, cpf)
        if emp is None:
            socio = categs & set(SOCIO_CATEGS)
            if not socio:
                res["faltam_admissoes"] += 1
                masked = f"{cpf[:3]}.***.***-{cpf[-2:]}"
                res["avisos"].append(f"Empregado CPF {masked} tem folha importada, mas a admissão (S-2200) não foi importada: "
                                     "busque os eventos do trabalhador no eSocial ou importe o XML da admissão.")
                continue
            if not nome:
                res["avisos"].append(f"Sócio/diretor CPF {cpf[:3]}.***.***-{cpf[-2:]}: o eSocial não informou o nome na folha. "
                                     "Importe o evento S-2300 (início de trabalhador sem vínculo) ou cadastre-o manualmente.")
                continue
            categ = sorted(socio)[0]
            inicio = date(int(sums[0][0][:4]), int(sums[0][0][5:7]), 1)
            pl = last["pro_labore"] or last["remuneracao"]
            emp = Employee(company_id=company.id, registration=_registration(db, company, None, cpf), kind=WorkerKind.SOCIO,
                           name=nome[:200], cpf=cpf, cpf_hash=blind_index(cpf), birth_date=nasc, admission_date=inicio,
                           contract_type=ContractType.NAO_SE_APLICA, job_title=SOCIO_CATEGS[categ], cbo=cbo, salary=pl,
                           weekly_hours=Decimal("44"), status=EmployeeStatus.ATIVO, esocial={"cod_categ": categ},
                           notes=(f"Cadastrado a partir das folhas importadas do eSocial. Início estimado pela primeira folha "
                                  f"importada ({sums[0][0]}): confira a data de entrada na sociedade. Pró-labore conforme a "
                                  f"folha de {last_per}."))
            db.add(emp)
            db.flush()
            add_event(db, emp, inicio, "ADMISSAO", f"Início como {emp.job_title} (folhas importadas do eSocial)",
                      {"salario": pl, "cargo": emp.job_title}, user)
            res["socios_cadastrados"] += 1
        else:
            changed = False
            if not emp.cbo and cbo:
                emp.cbo, changed = cbo, True
            if not emp.birth_date and nasc:
                emp.birth_date, changed = nasc, True
            if not emp.salary:
                v = last["pro_labore"] if emp.kind == WorkerKind.SOCIO else last["salario"]
                if v > 0:
                    emp.salary, changed = v, True
                    emp.notes = ((emp.notes or "") + f" Salário/pró-labore conforme a folha importada de {last_per}: confira.").strip()
            if not (emp.esocial or {}).get("cod_categ") and categs:
                emp.esocial, changed = {**(emp.esocial or {}), "cod_categ": sorted(categs)[0]}, True
            res["cadastros_completados"] += int(changed)
        res["folhas_vinculadas"] += link_worker(db, company, emp)
    db.flush()
    if user is not None and (res["socios_cadastrados"] or res["cadastros_completados"] or res["folhas_vinculadas"]):
        audit(db, user, "folha.cadastros_importados", "company", company.id, company_id=company.id,
              after={k: v for k, v in res.items() if k != "avisos"})
    return res


# ------------------------------------------------------------------ repetição da folha anterior

def _he_kind(meta: dict, it: dict) -> str:
    desc = (meta.get("descricao") or "").lower()
    return "horas_extras_100" if "100" in desc else "horas_extras_50"


def inputs_from_import(cfg, emp: Employee, info: dict) -> tuple[dict, list[str]]:
    """Lançamentos do cálculo mensal a partir do S-1200 do mês anterior."""
    inputs: dict = {"outros_proventos": [], "outros_descontos": []}
    skipped: list[str] = []
    num = lambda k: Decimal(str(inputs.get(k) or "0"))  # noqa: E731
    for dm, it, meta, v in _items(cfg, info):
        nat, tp = meta.get("natureza"), meta.get("tipo")
        desc = meta.get("descricao") or f"Rubrica {it.get('codigo')}"
        qtd = D.dec(it.get("qtd"))
        if not meta:
            skipped.append(f"{desc}: rubrica sem cadastro (S-1010) importado")
            continue
        if tp not in ("1", "2") or v <= 0:
            continue
        if nat in CALCULADAS or (nat or "").startswith(("5", "6")):
            continue  # salário, pró-labore, impostos, férias, 13º e rescisão: calculados pelo sistema
        if nat == "1003" and qtd:
            k = _he_kind(meta, it)
            inputs[k] = str(num(k) + qtd)
        elif nat == "9207" and (qtd or emp.salary):
            dias = qtd if qtd else (v / (emp.salary / 30)).quantize(Decimal("0.01"))
            inputs["faltas_dias"] = str(num("faltas_dias") + dias)
        elif nat == "9216":
            inputs["vale_transporte_custo"] = str(num("vale_transporte_custo") + v)
        elif nat == "9200":
            inputs["adiantamento"] = str(num("adiantamento") + v)
        elif tp == "1":
            inputs["outros_proventos"].append({"descricao": desc[:100], "valor": str(v), "inss": meta.get("cp") in CP_BASE,
                                               "irrf": meta.get("irrf") in IRRF_BASE, "fgts": meta.get("fgts") in FGTS_BASE})
        else:
            inputs["outros_descontos"].append({"descricao": desc[:100], "valor": str(v)})
    return {k: v for k, v in inputs.items() if v not in ([], None)}, skipped


def previous_inputs(db: Session, company: Company, competence: date, employees: list[Employee]) -> dict:
    """Lançamentos do mês anterior para cada funcionário: do cálculo do sistema, ou da folha importada do eSocial."""
    from app.models import PayrollRun, Payslip, RunKind
    from app.services import esocial as es
    prev = db.scalar(select(PayrollRun).where(PayrollRun.company_id == company.id, PayrollRun.kind == RunKind.MENSAL,
                                              PayrollRun.competence < competence)
                     .order_by(PayrollRun.competence.desc()).limit(1))
    out: dict = {"por_funcionario": {}, "origem": None, "competencia": None, "avisos": []}
    from_system = {}
    if prev is not None:
        from_system = {sl.employee_id: dict(sl.inputs or {}) for sl in db.scalars(select(Payslip).where(Payslip.run_id == prev.id))}
    imported = None
    cfg = None
    for e in employees:
        if e.id in from_system:
            out["por_funcionario"][e.id] = from_system[e.id]
            out["origem"] = out["origem"] or "SISTEMA"
            out["competencia"] = out["competencia"] or prev.competence.strftime("%Y-%m")
            continue
        if imported is None:
            imported = remunerations(db, company)
            cfg = es.config_for(db, company)
        cpf = only_digits(e.cpf)
        pers = sorted(p for (c, p) in imported if c == cpf and len(p) == 7 and p < competence.strftime("%Y-%m"))
        if not pers:
            continue
        inputs, skipped = inputs_from_import(cfg, e, imported[(cpf, pers[-1])])
        out["por_funcionario"][e.id] = inputs
        out["origem"] = out["origem"] if out["origem"] == "SISTEMA" else "ESOCIAL"
        out["competencia"] = out["competencia"] or pers[-1]
        out["avisos"] += [f"{e.name}: {s}" for s in skipped]
    return out
