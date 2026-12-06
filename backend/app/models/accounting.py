import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

Money = Numeric(18, 2)


class AccountType(str, enum.Enum):
    ATIVO = "ATIVO"
    PASSIVO = "PASSIVO"
    PATRIMONIO_LIQUIDO = "PATRIMONIO_LIQUIDO"
    RECEITA = "RECEITA"
    DESPESA = "DESPESA"


class Nature(str, enum.Enum):
    DEVEDORA = "D"
    CREDORA = "C"


class DreGroup(str, enum.Enum):
    RECEITA_BRUTA = "RECEITA_BRUTA"
    DEDUCOES = "DEDUCOES"
    CUSTOS = "CUSTOS"
    DESPESAS_OPERACIONAIS = "DESPESAS_OPERACIONAIS"
    OUTRAS_RECEITAS = "OUTRAS_RECEITAS"
    OUTRAS_DESPESAS = "OUTRAS_DESPESAS"
    RECEITAS_FINANCEIRAS = "RECEITAS_FINANCEIRAS"
    DESPESAS_FINANCEIRAS = "DESPESAS_FINANCEIRAS"
    IRPJ_CSLL = "IRPJ_CSLL"


class DfcGroup(str, enum.Enum):
    OPERACIONAL = "OPERACIONAL"
    INVESTIMENTO = "INVESTIMENTO"
    FINANCIAMENTO = "FINANCIAMENTO"


class Account(Base):
    """Conta do plano de contas. Sintéticas agrupam; só analíticas recebem lançamentos."""

    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        UniqueConstraint("company_id", "system_key"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(200))
    type: Mapped[AccountType] = mapped_column(Enum(AccountType, name="account_type"))
    nature: Mapped[Nature] = mapped_column(Enum(Nature, name="account_nature"))
    is_analytic: Mapped[bool] = mapped_column(Boolean)
    level: Mapped[int] = mapped_column(Integer)
    dre_group: Mapped[DreGroup | None] = mapped_column(Enum(DreGroup, name="dre_group"))
    # Código da conta no plano referencial da RFB (ECD/ECF), informado pelo contador.
    referencial_code: Mapped[str | None] = mapped_column(String(40))
    # Atividade na DFC da contrapartida de caixa. Vazio = herda da conta superior / regra padrão.
    dfc_group: Mapped[DfcGroup | None] = mapped_column(Enum(DfcGroup, name="dfc_group"))
    # Identificador estável usado pelo motor de classificação (ex.: "despesa_energia").
    system_key: Mapped[str | None] = mapped_column(String(60))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CostCenterKind(str, enum.Enum):
    CENTRO_CUSTO = "CENTRO_CUSTO"
    DEPARTAMENTO = "DEPARTAMENTO"
    PROJETO = "PROJETO"


class CostCenter(Base):
    __tablename__ = "cost_centers"
    __table_args__ = (UniqueConstraint("company_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[CostCenterKind] = mapped_column(Enum(CostCenterKind, name="cost_center_kind"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class StandardHistory(Base):
    """Histórico contábil padronizado."""

    __tablename__ = "standard_histories"
    __table_args__ = (UniqueConstraint("company_id", "code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(String(300))


class PeriodStatus(str, enum.Enum):
    ABERTO = "ABERTO"
    ENCERRADO = "ENCERRADO"


class AccountingPeriod(Base):
    __tablename__ = "accounting_periods"
    __table_args__ = (
        UniqueConstraint("company_id", "year", "month"),
        CheckConstraint("month between 1 and 12", name="ck_period_month"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    status: Mapped[PeriodStatus] = mapped_column(Enum(PeriodStatus, name="period_status"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class EntryOrigin(str, enum.Enum):
    MANUAL = "MANUAL"
    BANCO = "BANCO"  # gerado a partir de extrato bancário classificado
    ESTORNO = "ESTORNO"
    ENCERRAMENTO = "ENCERRAMENTO"
    RATEIO = "RATEIO"
    FINANCEIRO = "FINANCEIRO"
    FOLHA = "FOLHA"
    FISCAL = "FISCAL"  # notas fiscais importadas ou emitidas


class EntryStatus(str, enum.Enum):
    CONTABILIZADO = "CONTABILIZADO"
    ESTORNADO = "ESTORNADO"


class JournalEntry(Base):
    """Lançamento contábil. Imutável depois de contabilizado: correções só por estorno."""

    __tablename__ = "journal_entries"
    __table_args__ = (
        UniqueConstraint("company_id", "number"),
        Index("ix_entries_company_date", "company_id", "date"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    number: Mapped[int] = mapped_column(Integer)
    date: Mapped[date] = mapped_column(Date)
    history: Mapped[str] = mapped_column(Text)
    document: Mapped[str | None] = mapped_column(String(60))
    origin: Mapped[EntryOrigin] = mapped_column(Enum(EntryOrigin, name="entry_origin"))
    status: Mapped[EntryStatus] = mapped_column(Enum(EntryStatus, name="entry_status"))
    reversal_of_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), unique=True)
    reversed_by_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"))
    reversal_reason: Mapped[str | None] = mapped_column(Text)
    total: Mapped[Decimal] = mapped_column(Money)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    lines: Mapped[list["JournalLine"]] = relationship(
        back_populates="entry", order_by="JournalLine.id", foreign_keys="JournalLine.entry_id"
    )


class JournalLine(Base):
    __tablename__ = "journal_lines"
    __table_args__ = (
        CheckConstraint(
            "debit >= 0 and credit >= 0 and ((debit > 0 and credit = 0) or (credit > 0 and debit = 0))",
            name="ck_line_one_side",
        ),
        Index("ix_lines_account", "account_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    debit: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    credit: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    cost_center_id: Mapped[int | None] = mapped_column(ForeignKey("cost_centers.id"))
    history: Mapped[str | None] = mapped_column(Text)

    entry: Mapped[JournalEntry] = relationship(back_populates="lines", foreign_keys=[entry_id])
    account: Mapped[Account] = relationship()
