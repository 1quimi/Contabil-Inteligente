"""Cadastro de funcionários e sócios, dependentes e histórico contratual/salarial."""
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ContractType, Employee, EmployeeEvent, EmployeeStatus, User, WorkerKind
from app.security import blind_index
from app.services.common import DomainError, audit, money, only_digits, valid_cpf

EVENT_LABELS = {"ADMISSAO": "Admissão", "SALARIO": "Alteração salarial", "CARGO": "Alteração de cargo",
                "AFASTAMENTO": "Afastamento", "RETORNO": "Retorno de afastamento", "DESLIGAMENTO": "Desligamento",
                "REINTEGRACAO": "Reintegração", "CADASTRO": "Alteração cadastral",
                "CADASTRAL": "Alteração de dados pessoais (eSocial S-2205)", "TERMINO": "Término (sócio/diretor)"}
# Campos que o eSocial recebe no S-2205 (alteração de dados cadastrais)
ESOCIAL_PERSONAL = {"name": "nome", "email": "e-mail"}


def personal_change(db: Session, emp: Employee, fields: list[str], user: User | None) -> EmployeeEvent | None:
    """Registra a alteração de dados pessoais para o S-2205 (o evento leva o cadastro como estiver ao ser gerado)."""
    from app.models import ESocialEvent, ESocialStatus

    if not fields:
        return None
    # Só interessa ao eSocial se a admissão (S-2200) ou o início (S-2300) já foi transmitido; antes disso o próprio
    # evento inicial, gerado de novo, leva os dados atuais.
    sent = db.scalar(select(ESocialEvent.id).where(
        ESocialEvent.company_id == emp.company_id, ESocialEvent.reference.in_([f"S-2200:emp:{emp.id}", f"S-2300:emp:{emp.id}"]),
        ESocialEvent.status.in_([ESocialStatus.ENVIADO, ESocialStatus.ACEITO])).limit(1))
    if sent is None:
        return None
    return add_event(db, emp, date.today(), "CADASTRAL", "Dados pessoais alterados: " + ", ".join(sorted(set(fields))), {}, user)


def add_event(db: Session, emp: Employee, d: date, kind: str, description: str, data: dict, user: User | None) -> EmployeeEvent:
    ev = EmployeeEvent(employee_id=emp.id, date=d, kind=kind, description=description,
                       data={k: str(v) if isinstance(v, (Decimal, date)) else v for k, v in data.items()},
                       created_by=user.id if user else None)
    db.add(ev)
    return ev


def validate_pis(pis: str | None) -> str | None:
    d = only_digits(pis)
    if not d:
        return None
    if len(d) != 11:
        raise DomainError("PIS/PASEP/NIT deve ter 11 dígitos.")
    w = [3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    r = 11 - sum(int(a) * b for a, b in zip(d[:10], w)) % 11
    if (0 if r >= 10 else r) != int(d[10]):
        raise DomainError("PIS/PASEP/NIT inválido.")
    return d


def create_employee(db: Session, company_id: int, user: User, data: dict) -> Employee:
    cpf = only_digits(data["cpf"])
    if not valid_cpf(cpf):
        raise DomainError("CPF inválido.")
    idx = blind_index(cpf)
    if db.scalar(select(Employee.id).where(Employee.company_id == company_id, Employee.cpf_hash == idx,
                                           Employee.status != EmployeeStatus.DESLIGADO)):
        raise DomainError("Já existe cadastro ativo com este CPF.", status_code=409)
    if db.scalar(select(Employee.id).where(Employee.company_id == company_id, Employee.registration == data["registration"])):
        raise DomainError("Matrícula já utilizada.", status_code=409)
    kind = data["kind"]
    salary = money(data["salary"])
    if salary <= 0:
        raise DomainError("Informe o salário (ou pró-labore) mensal.")
    emp = Employee(
        company_id=company_id, registration=data["registration"], kind=kind, name=data["name"].strip(), cpf=cpf, cpf_hash=idx,
        pis=validate_pis(data.get("pis")), birth_date=data.get("birth_date"), email=data.get("email"),
        admission_date=data["admission_date"],
        contract_type=ContractType.NAO_SE_APLICA if kind == WorkerKind.SOCIO else data.get("contract_type") or ContractType.INDETERMINADO,
        contract_end=data.get("contract_end"), job_title=data["job_title"].strip(), cbo=only_digits(data.get("cbo")) or None,
        salary=salary, weekly_hours=Decimal(str(data.get("weekly_hours") or 44)), cost_center_id=data.get("cost_center_id"),
        status=EmployeeStatus.ATIVO, bank_info=data.get("bank_info") or None, notes=data.get("notes"),
    )
    db.add(emp)
    db.flush()
    add_event(db, emp, emp.admission_date, "ADMISSAO" if kind == WorkerKind.EMPREGADO else "CADASTRO",
              f"{'Admissão' if kind == WorkerKind.EMPREGADO else 'Início do pró-labore'} como {emp.job_title}",
              {"salario": salary, "cargo": emp.job_title}, user)
    audit(db, user, "funcionario.criar", "employee", emp.id, company_id=company_id,
          after={"nome": emp.name, "matricula": emp.registration, "cargo": emp.job_title})
    return emp


UPDATABLE = ("name", "pis", "birth_date", "email", "contract_type", "contract_end", "cbo", "weekly_hours", "cost_center_id",
             "bank_info", "notes")


def update_employee(db: Session, emp: Employee, user: User, data: dict) -> Employee:
    changed = {}
    for k in UPDATABLE:
        if k not in data:
            continue
        v = data[k]
        if k == "pis":
            v = validate_pis(v)
        if k == "cbo":
            v = only_digits(v) or None
        if k == "weekly_hours":
            v = Decimal(str(v or 44))
        if getattr(emp, k) != v:
            changed[k] = True  # valores sensíveis (dados bancários) não vão para a auditoria
            setattr(emp, k, v)
    if changed:
        add_event(db, emp, date.today(), "CADASTRO", "Alteração cadastral: " + ", ".join(sorted(changed)), {}, user)
        personal_change(db, emp, [ESOCIAL_PERSONAL[k] for k in changed if k in ESOCIAL_PERSONAL], user)
        audit(db, user, "funcionario.editar", "employee", emp.id, company_id=emp.company_id, after={"campos": sorted(changed)})
    return emp


def change_contract(db: Session, emp: Employee, user: User, d: date, salary: Decimal | None, job_title: str | None,
                    cbo: str | None, reason: str) -> Employee:
    if emp.status == EmployeeStatus.DESLIGADO:
        raise DomainError("Funcionário desligado.")
    if not reason or len(reason.strip()) < 3:
        raise DomainError("Informe o motivo.")
    if salary is not None:
        salary = money(salary)
        if salary <= 0:
            raise DomainError("Salário inválido.")
        if salary != emp.salary:
            add_event(db, emp, d, "SALARIO", f"Salário de {emp.salary} para {salary}: {reason.strip()}",
                      {"de": emp.salary, "para": salary}, user)
            emp.salary = salary
    if job_title and job_title.strip() != emp.job_title:
        add_event(db, emp, d, "CARGO", f"Cargo de {emp.job_title} para {job_title.strip()}: {reason.strip()}",
                  {"de": emp.job_title, "para": job_title.strip(), "cbo": only_digits(cbo) or None}, user)
        emp.job_title = job_title.strip()
        emp.cbo = only_digits(cbo) or emp.cbo
    audit(db, user, "funcionario.alterar_contrato", "employee", emp.id, company_id=emp.company_id,
          after={"data": d.isoformat(), "motivo": reason.strip()})
    return emp


def set_leave(db: Session, emp: Employee, user: User, d: date, on_leave: bool, reason: str,
              cod_mot_afast: str | None = None) -> Employee:
    if emp.status == EmployeeStatus.DESLIGADO:
        raise DomainError("Funcionário desligado.")
    if not reason or len(reason.strip()) < 3:
        raise DomainError("Informe o motivo.")
    data = {}
    if on_leave and cod_mot_afast:
        from app.services.esocial import MOTIVOS_AFAST
        if cod_mot_afast not in MOTIVOS_AFAST:
            raise DomainError("Motivo de afastamento do eSocial inválido.")
        data["cod_mot_afast"] = cod_mot_afast
    emp.status = EmployeeStatus.AFASTADO if on_leave else EmployeeStatus.ATIVO
    add_event(db, emp, d, "AFASTAMENTO" if on_leave else "RETORNO", reason.strip(), data, user)
    audit(db, user, "funcionario.afastamento" if on_leave else "funcionario.retorno", "employee", emp.id, company_id=emp.company_id)
    return emp
