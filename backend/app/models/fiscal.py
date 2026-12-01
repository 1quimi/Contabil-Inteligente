"""Documentos fiscais: NFS-e (Ambiente de Dados Nacional) e apoio ao Fator R do Simples Nacional."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.accounting import Money
from app.models.identity import JSONType


class NfseDocument(Base):
    """NFS-e no padrão nacional, distribuída pelo ADN (ou lida de um arquivo XML). Guardada uma vez por chave de acesso."""

    __tablename__ = "nfse_documents"
    __table_args__ = (UniqueConstraint("company_id", "chave"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    chave: Mapped[str] = mapped_column(String(60))
    nsu: Mapped[int | None] = mapped_column(BigInteger)
    origem: Mapped[str] = mapped_column(String(10))  # ADN ou ARQUIVO
    direcao: Mapped[str] = mapped_column(String(10))  # EMITIDA (empresa prestou), RECEBIDA (empresa tomou), TERCEIRO
    numero: Mapped[str | None] = mapped_column(String(20))
    emissao: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    competencia: Mapped[date | None] = mapped_column(Date, index=True)
    valor_servicos: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    valor_liquido: Mapped[Decimal | None] = mapped_column(Money)
    valor_iss: Mapped[Decimal | None] = mapped_column(Money)
    emitente_doc: Mapped[str | None] = mapped_column(String(14))
    emitente_nome: Mapped[str | None] = mapped_column(String(200))
    tomador_doc: Mapped[str | None] = mapped_column(String(14))
    tomador_nome: Mapped[str | None] = mapped_column(String(200))
    municipio: Mapped[str | None] = mapped_column(String(7))
    descricao: Mapped[str | None] = mapped_column(String(500))
    situacao: Mapped[str] = mapped_column(String(12), default="NORMAL")  # NORMAL, CANCELADA, SUBSTITUIDA
    eventos: Mapped[list] = mapped_column(JSONType, default=list)
    xml: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NfseSync(Base):
    """Situação da distribuição por NSU no ADN para uma empresa (último NSU lido, próxima consulta permitida)."""

    __tablename__ = "nfse_syncs"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    environment: Mapped[int] = mapped_column(Integer, default=1)  # 1 produção, 2 produção restrita
    certificate_id: Mapped[int | None] = mapped_column(ForeignKey("certificates.id"))
    ult_nsu: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(12), default="NUNCA")  # NUNCA, OK, ERRO, AGUARDANDO
    message: Mapped[str | None] = mapped_column(String(500))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_allowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict] = mapped_column(JSONType, default=dict)  # eventos de notas ainda não recebidas, log
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class FatorRMonth(Base):
    """Valores informados manualmente para o Fator R (meses sem folha/notas no sistema, ou ajustes)."""

    __tablename__ = "fator_r_months"
    __table_args__ = (UniqueConstraint("company_id", "competence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    competence: Mapped[date] = mapped_column(Date)
    payroll: Mapped[Decimal | None] = mapped_column(Money)  # folha + encargos (substitui o apurado)
    revenue: Mapped[Decimal | None] = mapped_column(Money)  # receita bruta (substitui a apurada)
    note: Mapped[str | None] = mapped_column(String(300))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
