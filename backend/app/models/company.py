import enum
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.identity import JSONType
from app.security import EncryptedString


class TaxRegime(str, enum.Enum):
    MEI = "MEI"
    SIMPLES_NACIONAL = "SIMPLES_NACIONAL"
    LUCRO_PRESUMIDO = "LUCRO_PRESUMIDO"
    LUCRO_REAL = "LUCRO_REAL"
    LUCRO_ARBITRADO = "LUCRO_ARBITRADO"
    IMUNE_ISENTA = "IMUNE_ISENTA"


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (UniqueConstraint("office_id", "cnpj"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), index=True)
    razao_social: Mapped[str] = mapped_column(String(200))
    nome_fantasia: Mapped[str | None] = mapped_column(String(200))
    cnpj: Mapped[str] = mapped_column(String(14))
    inscricao_estadual: Mapped[str | None] = mapped_column(String(20))
    inscricao_municipal: Mapped[str | None] = mapped_column(String(20))
    cnae_principal: Mapped[str | None] = mapped_column(String(7))
    cnaes_secundarios: Mapped[list | None] = mapped_column(JSONType)
    logradouro: Mapped[str | None] = mapped_column(String(200))
    numero: Mapped[str | None] = mapped_column(String(20))
    complemento: Mapped[str | None] = mapped_column(String(100))
    bairro: Mapped[str | None] = mapped_column(String(100))
    municipio: Mapped[str | None] = mapped_column(String(100))
    codigo_municipio_ibge: Mapped[str | None] = mapped_column(String(7))
    uf: Mapped[str | None] = mapped_column(String(2))
    cep: Mapped[str | None] = mapped_column(String(8))
    regime_tributario: Mapped[TaxRegime] = mapped_column(Enum(TaxRegime, name="tax_regime"))
    natureza_juridica: Mapped[str | None] = mapped_column(String(5))
    data_abertura: Mapped[date | None] = mapped_column(Date)
    responsavel_nome: Mapped[str | None] = mapped_column(String(200))
    responsavel_cpf: Mapped[str | None] = mapped_column(EncryptedString(300))
    contador_nome: Mapped[str | None] = mapped_column(String(200))
    contador_crc: Mapped[str | None] = mapped_column(String(30))
    contador_cpf: Mapped[str | None] = mapped_column(EncryptedString(300))
    # Classificação: lançamentos de alta confiança (regras aprovadas) são contabilizados automaticamente.
    auto_post_high_confidence: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Maior número de lançamento já apagado pelo expurgo de estornos (a numeração nunca reaproveita um número).
    last_purged_entry_number: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
