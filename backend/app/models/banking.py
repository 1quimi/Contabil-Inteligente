import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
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
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.accounting import Money


class BankAccount(Base):
    __tablename__ = "bank_accounts"
    __table_args__ = (UniqueConstraint("company_id", "bank_code", "agency", "account_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    bank_code: Mapped[str] = mapped_column(String(10))
    bank_name: Mapped[str] = mapped_column(String(100))
    agency: Mapped[str] = mapped_column(String(20))
    account_number: Mapped[str] = mapped_column(String(30))
    description: Mapped[str | None] = mapped_column(String(100))
    # Conta contábil analítica (em Disponibilidades) que representa esta conta bancária.
    ledger_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class OfxImport(Base):
    __tablename__ = "ofx_imports"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_sha256: Mapped[str] = mapped_column(String(64), index=True)
    org: Mapped[str | None] = mapped_column(String(100))
    fid: Mapped[str | None] = mapped_column(String(20))
    file_bank_id: Mapped[str | None] = mapped_column(String(20))
    file_branch_id: Mapped[str | None] = mapped_column(String(30))
    file_account_id: Mapped[str | None] = mapped_column(String(40))
    currency: Mapped[str | None] = mapped_column(String(3))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    ledger_balance: Mapped[Decimal | None] = mapped_column(Money)
    ledger_balance_date: Mapped[date | None] = mapped_column(Date)
    total_transactions: Mapped[int] = mapped_column(Integer)
    imported_transactions: Mapped[int] = mapped_column(Integer)
    duplicate_transactions: Mapped[int] = mapped_column(Integer)
    imported_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TxStatus(str, enum.Enum):
    PENDENTE = "PENDENTE"  # sem classificação aprovada
    CONTABILIZADO = "CONTABILIZADO"  # lançamento contábil gerado a partir desta movimentação
    CONCILIADO = "CONCILIADO"  # vinculado a um lançamento contábil já existente
    IGNORADO = "IGNORADO"  # descartado pelo usuário (ex.: duplicidade do banco), com motivo


class TxNature(str, enum.Enum):
    RECEITA = "RECEITA"
    DESPESA = "DESPESA"
    TRANSFERENCIA_INTERNA = "TRANSFERENCIA_INTERNA"
    EMPRESTIMO = "EMPRESTIMO"
    APORTE = "APORTE"
    ESTORNO = "ESTORNO"
    APLICACAO = "APLICACAO"
    TRIBUTO = "TRIBUTO"
    PATRIMONIAL = "PATRIMONIAL"  # movimenta ativo/passivo sem afetar resultado


class Confidence(str, enum.Enum):
    ALTA = "ALTA"
    MEDIA = "MEDIA"
    BAIXA = "BAIXA"


class BankTransaction(Base):
    __tablename__ = "bank_transactions"
    __table_args__ = (
        UniqueConstraint("bank_account_id", "dedupe_key"),
        Index("ix_banktx_company_status", "company_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"), index=True)
    import_id: Mapped[int] = mapped_column(ForeignKey("ofx_imports.id"), index=True)
    fitid: Mapped[str | None] = mapped_column(String(255))
    dedupe_key: Mapped[str] = mapped_column(String(64))
    date: Mapped[date] = mapped_column(Date, index=True)
    amount: Mapped[Decimal] = mapped_column(Money)  # positivo = entrada, negativo = saída
    trntype: Mapped[str | None] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text)
    checknum: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[TxStatus] = mapped_column(Enum(TxStatus, name="tx_status"))
    possible_duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("bank_transactions.id"))
    # Sugestão do motor de classificação
    suggested_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    suggested_cost_center_id: Mapped[int | None] = mapped_column(ForeignKey("cost_centers.id"))
    suggested_nature: Mapped[TxNature | None] = mapped_column(Enum(TxNature, name="tx_nature"))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    confidence_level: Mapped[Confidence | None] = mapped_column(Enum(Confidence, name="confidence_level"))
    classification_reason: Mapped[str | None] = mapped_column(Text)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("classification_rules.id"))
    journal_entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"))
    ignore_reason: Mapped[str | None] = mapped_column(Text)


class MatchType(str, enum.Enum):
    CONTEM = "CONTEM"
    COMECA_COM = "COMECA_COM"
    IGUAL = "IGUAL"
    REGEX = "REGEX"


class Direction(str, enum.Enum):
    ENTRADA = "ENTRADA"
    SAIDA = "SAIDA"
    AMBOS = "AMBOS"


class ClassificationRule(Base):
    """Regra aprovada pelo usuário. Com auto_approve=True gera classificação de ALTA confiança."""

    __tablename__ = "classification_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    match_type: Mapped[MatchType] = mapped_column(Enum(MatchType, name="match_type"))
    pattern: Mapped[str] = mapped_column(String(300))
    direction: Mapped[Direction] = mapped_column(Enum(Direction, name="direction"))
    min_amount: Mapped[Decimal | None] = mapped_column(Money)
    max_amount: Mapped[Decimal | None] = mapped_column(Money)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    cost_center_id: Mapped[int | None] = mapped_column(ForeignKey("cost_centers.id"))
    nature: Mapped[TxNature] = mapped_column(Enum(TxNature, name="tx_nature"))
    history_template: Mapped[str | None] = mapped_column(String(300))
    auto_approve: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    times_applied: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LearnedPattern(Base):
    """Memória de classificações aprovadas: descrição normalizada -> conta escolhida."""

    __tablename__ = "learned_patterns"
    __table_args__ = (UniqueConstraint("company_id", "key", "direction", "account_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    key: Mapped[str] = mapped_column(String(200), index=True)
    direction: Mapped[Direction] = mapped_column(Enum(Direction, name="direction"))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    cost_center_id: Mapped[int | None] = mapped_column(ForeignKey("cost_centers.id"))
    nature: Mapped[TxNature] = mapped_column(Enum(TxNature, name="tx_nature"))
    count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReconMethod(str, enum.Enum):
    GERADO = "GERADO"  # lançamento criado a partir da própria movimentação
    AUTOMATICO = "AUTOMATICO"
    MANUAL = "MANUAL"


class Reconciliation(Base):
    __tablename__ = "reconciliations"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    bank_transaction_id: Mapped[int] = mapped_column(ForeignKey("bank_transactions.id"), unique=True)
    journal_line_id: Mapped[int] = mapped_column(ForeignKey("journal_lines.id"), unique=True)
    method: Mapped[ReconMethod] = mapped_column(Enum(ReconMethod, name="recon_method"))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
