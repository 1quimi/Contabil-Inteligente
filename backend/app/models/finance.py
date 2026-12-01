import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.accounting import Money
from app.models.identity import JSONType


class PartyKind(str, enum.Enum):
    CLIENTE = "CLIENTE"
    FORNECEDOR = "FORNECEDOR"
    AMBOS = "AMBOS"


class Party(Base):
    """Cliente ou fornecedor da empresa."""

    __tablename__ = "parties"
    __table_args__ = (UniqueConstraint("company_id", "document"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    kind: Mapped[PartyKind] = mapped_column(Enum(PartyKind, name="party_kind"))
    name: Mapped[str] = mapped_column(String(200))
    document: Mapped[str | None] = mapped_column(String(14))  # CPF ou CNPJ (somente dígitos)
    email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(30))
    default_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TitleKind(str, enum.Enum):
    PAGAR = "PAGAR"
    RECEBER = "RECEBER"


class TitleStatus(str, enum.Enum):
    ABERTO = "ABERTO"
    PARCIAL = "PARCIAL"
    QUITADO = "QUITADO"
    CANCELADO = "CANCELADO"


class Title(Base):
    """Título a pagar ou a receber (uma parcela)."""

    __tablename__ = "titles"
    __table_args__ = (Index("ix_titles_company_due", "company_id", "kind", "due_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    kind: Mapped[TitleKind] = mapped_column(Enum(TitleKind, name="title_kind"))
    party_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), index=True)
    description: Mapped[str] = mapped_column(String(300))
    document_number: Mapped[str | None] = mapped_column(String(60))
    issue_date: Mapped[date] = mapped_column(Date)
    competence_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Money)
    paid_principal: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    # Conta de resultado/patrimonial da operação (ex.: despesa com aluguel, receita de serviços)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    cost_center_id: Mapped[int | None] = mapped_column(ForeignKey("cost_centers.id"))
    installment: Mapped[int] = mapped_column(Integer, default=1)
    installments: Mapped[int] = mapped_column(Integer, default=1)
    group_key: Mapped[str | None] = mapped_column(String(40), index=True)
    late_fee_pct: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=Decimal("0"))  # multa (%)
    monthly_interest_pct: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=Decimal("0"))  # juros ao mês (%), pro rata dia
    status: Mapped[TitleStatus] = mapped_column(Enum(TitleStatus, name="title_status"))
    accrual_entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def open_amount(self) -> Decimal:
        return self.amount - self.paid_principal


class SettlementStatus(str, enum.Enum):
    ATIVA = "ATIVA"
    ESTORNADA = "ESTORNADA"


class Settlement(Base):
    """Baixa (pagamento ou recebimento) de um título."""

    __tablename__ = "settlements"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    principal: Mapped[Decimal] = mapped_column(Money)
    interest: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    fine: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    discount: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Money)
    bank_account_id: Mapped[int | None] = mapped_column(ForeignKey("bank_accounts.id"))
    cash_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    bank_transaction_id: Mapped[int | None] = mapped_column(ForeignKey("bank_transactions.id"))
    journal_entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"))
    status: Mapped[SettlementStatus] = mapped_column(Enum(SettlementStatus, name="settlement_status"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BankTransfer(Base):
    __tablename__ = "bank_transfers"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    from_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    to_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Money)
    description: Mapped[str] = mapped_column(String(300))
    journal_entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FinancialNotes(Base):
    """Notas explicativas redigidas pelo contador para um exercício."""

    __tablename__ = "financial_notes"
    __table_args__ = (UniqueConstraint("company_id", "year"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    year: Mapped[int] = mapped_column(Integer)
    sections: Mapped[list] = mapped_column(JSONType)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
