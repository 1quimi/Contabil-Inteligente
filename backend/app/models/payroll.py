import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.accounting import Money
from app.models.identity import JSONType
from app.security import EncryptedString


class WorkerKind(str, enum.Enum):
    EMPREGADO = "EMPREGADO"  # CLT
    SOCIO = "SOCIO"  # pró-labore (contribuinte individual)


class ContractType(str, enum.Enum):
    INDETERMINADO = "INDETERMINADO"
    DETERMINADO = "DETERMINADO"
    EXPERIENCIA = "EXPERIENCIA"
    APRENDIZ = "APRENDIZ"
    NAO_SE_APLICA = "NAO_SE_APLICA"  # sócio


class EmployeeStatus(str, enum.Enum):
    ATIVO = "ATIVO"
    AFASTADO = "AFASTADO"
    DESLIGADO = "DESLIGADO"


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (UniqueConstraint("company_id", "registration"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    registration: Mapped[str] = mapped_column(String(20))  # matrícula
    kind: Mapped[WorkerKind] = mapped_column(Enum(WorkerKind, name="worker_kind"))
    name: Mapped[str] = mapped_column(String(200))
    cpf: Mapped[str] = mapped_column(EncryptedString(300))
    cpf_hash: Mapped[str] = mapped_column(String(64), index=True)  # busca/unicidade sem decifrar
    pis: Mapped[str | None] = mapped_column(String(11))
    birth_date: Mapped[date | None] = mapped_column(Date)
    email: Mapped[str | None] = mapped_column(String(254))
    admission_date: Mapped[date] = mapped_column(Date)
    termination_date: Mapped[date | None] = mapped_column(Date)
    contract_type: Mapped[ContractType] = mapped_column(Enum(ContractType, name="contract_type"))
    contract_end: Mapped[date | None] = mapped_column(Date)
    job_title: Mapped[str] = mapped_column(String(120))
    cbo: Mapped[str | None] = mapped_column(String(6))
    salary: Mapped[Decimal] = mapped_column(Money)  # salário ou pró-labore mensal vigente
    weekly_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("44"))
    cost_center_id: Mapped[int | None] = mapped_column(ForeignKey("cost_centers.id"))
    status: Mapped[EmployeeStatus] = mapped_column(Enum(EmployeeStatus, name="employee_status"))
    bank_info: Mapped[str | None] = mapped_column(EncryptedString(500))
    notes: Mapped[str | None] = mapped_column(Text)
    esocial: Mapped[dict] = mapped_column(JSONType, default=dict)  # dados exigidos pelo eSocial (sexo, endereço...)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DependentRelation(str, enum.Enum):
    FILHO = "FILHO"
    CONJUGE = "CONJUGE"
    COMPANHEIRO = "COMPANHEIRO"
    ENTEADO = "ENTEADO"
    PAI_MAE = "PAI_MAE"
    OUTRO = "OUTRO"


class Dependent(Base):
    __tablename__ = "dependents"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    cpf: Mapped[str | None] = mapped_column(EncryptedString(300))
    birth_date: Mapped[date | None] = mapped_column(Date)
    relation: Mapped[DependentRelation] = mapped_column(Enum(DependentRelation, name="dependent_relation"))
    irrf: Mapped[bool] = mapped_column(Boolean, default=True)  # dedução no IRRF
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class EmployeeEvent(Base):
    """Histórico contratual e salarial (admissão, reajustes, mudança de cargo, afastamentos, desligamento)."""

    __tablename__ = "employee_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(String(500))
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaxTableKind(str, enum.Enum):
    INSS = "INSS"
    IRRF = "IRRF"


class TaxTable(Base):
    """Tabela legal versionada por início de vigência (vale para todas as empresas do escritório)."""

    __tablename__ = "tax_tables"
    __table_args__ = (UniqueConstraint("office_id", "kind", "valid_from"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    office_id: Mapped[int | None] = mapped_column(ForeignKey("offices.id"))  # nulo = tabela oficial fornecida
    kind: Mapped[TaxTableKind] = mapped_column(Enum(TaxTableKind, name="tax_table_kind"))
    valid_from: Mapped[date] = mapped_column(Date)
    data: Mapped[dict] = mapped_column(JSONType)
    source: Mapped[str] = mapped_column(String(300))  # ato legal
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PayrollSettings(Base):
    """Encargos patronais da empresa (dependem do enquadramento: Simples, CNAE/RAT, FAP, terceiros)."""

    __tablename__ = "payroll_settings"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    employer_inss_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4))  # 20% ou 0% (Simples anexos I a III, V)
    rat_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("0"))  # 1, 2 ou 3%
    fap: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("1"))  # 0,5 a 2,0
    third_parties_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("0"))  # terceiros (FPAS)
    fgts_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("8"))
    configured: Mapped[bool] = mapped_column(Boolean, default=False)


class RunKind(str, enum.Enum):
    MENSAL = "MENSAL"
    FERIAS = "FERIAS"
    DECIMO_PRIMEIRA = "DECIMO_PRIMEIRA"
    DECIMO_SEGUNDA = "DECIMO_SEGUNDA"
    RESCISAO = "RESCISAO"


class RunStatus(str, enum.Enum):
    RASCUNHO = "RASCUNHO"
    FECHADA = "FECHADA"


class PayrollRun(Base):
    __tablename__ = "payroll_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    kind: Mapped[RunKind] = mapped_column(Enum(RunKind, name="run_kind"))
    competence: Mapped[date] = mapped_column(Date)  # primeiro dia do mês de competência
    payment_date: Mapped[date] = mapped_column(Date)
    status: Mapped[RunStatus] = mapped_column(Enum(RunStatus, name="run_status"))
    params: Mapped[dict] = mapped_column(JSONType, default=dict)  # férias/rescisão: funcionário, datas, tipo
    journal_entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Payslip(Base):
    __tablename__ = "payslips"
    __table_args__ = (UniqueConstraint("run_id", "employee_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("payroll_runs.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    inputs: Mapped[dict] = mapped_column(JSONType, default=dict)  # lançamentos variáveis informados
    items: Mapped[list] = mapped_column(JSONType, default=list)  # rubricas calculadas
    gross: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    deductions: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    net: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    bases: Mapped[dict] = mapped_column(JSONType, default=dict)  # bases e encargos (INSS, FGTS, IRRF, patronal)
    memo: Mapped[list] = mapped_column(JSONType, default=list)  # memória de cálculo
