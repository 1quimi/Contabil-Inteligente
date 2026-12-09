"""Certificados digitais A1 e eSocial (eventos, lotes, configuração por empresa)."""
import enum
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.identity import JSONType
from app.security import EncryptedString


class CertSource(str, enum.Enum):
    PFX = "PFX"  # arquivo .pfx/.p12 enviado; guardado criptografado no banco
    WINDOWS = "WINDOWS"  # instalado no Windows (repositório Pessoal do usuário); a chave nunca sai de lá


class Certificate(Base):
    """Certificado A1 do escritório (procurador) ou de uma empresa.

    A senha e o arquivo só existem criptografados no banco e nunca voltam ao navegador nem vão para logs.
    """

    __tablename__ = "certificates"
    id: Mapped[int] = mapped_column(primary_key=True)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), index=True)  # nulo = do escritório
    source: Mapped[CertSource] = mapped_column(Enum(CertSource, name="cert_source"))
    label: Mapped[str] = mapped_column(String(120))
    subject: Mapped[str] = mapped_column(String(500))
    holder_name: Mapped[str] = mapped_column(String(200))
    holder_doc: Mapped[str | None] = mapped_column(String(14))  # CNPJ ou CPF do titular (ICP-Brasil)
    issuer: Mapped[str] = mapped_column(String(500))
    serial: Mapped[str] = mapped_column(String(80))
    thumbprint: Mapped[str] = mapped_column(String(64))  # SHA-1 (identificação no Windows)
    not_before: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    not_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    pfx: Mapped[str | None] = mapped_column(EncryptedString())  # base64 do .pfx, criptografado
    password: Mapped[str | None] = mapped_column(EncryptedString(500))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CertificateUse(Base):
    """Registro de cada uso do certificado (assinatura, transmissão, consulta)."""

    __tablename__ = "certificate_uses"
    id: Mapped[int] = mapped_column(primary_key=True)
    certificate_id: Mapped[int] = mapped_column(ForeignKey("certificates.id"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str | None] = mapped_column(String(300))
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ESocialConfig(Base):
    """Dados do empregador para o eSocial. Nada é enviado sem configuração completa e certificado válido."""

    __tablename__ = "esocial_configs"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    environment: Mapped[int] = mapped_column(Integer, default=2)  # 1 produção, 2 produção restrita
    certificate_id: Mapped[int | None] = mapped_column(ForeignKey("certificates.id"))
    class_trib: Mapped[str | None] = mapped_column(String(2))  # Tabela 08
    ind_des_folha: Mapped[int] = mapped_column(Integer, default=0)
    ind_opt_reg_eletron: Mapped[int] = mapped_column(Integer, default=1)
    fpas: Mapped[str | None] = mapped_column(String(3))  # Tabela 04
    cod_tercs: Mapped[str | None] = mapped_column(String(4))
    cnpj_sindicato: Mapped[str | None] = mapped_column(String(14))  # sindicato da categoria (padrão da empresa)
    data_base: Mapped[int | None] = mapped_column(Integer)  # mês da data-base da categoria
    start_period: Mapped[str | None] = mapped_column(String(7))  # AAAA-MM de início da validade das tabelas
    data: Mapped[dict] = mapped_column(JSONType, default=dict)


class ESocialStatus(str, enum.Enum):
    PENDENTE = "PENDENTE"  # gerado e válido no XSD, aguardando envio
    INVALIDO = "INVALIDO"  # falhou na validação do XSD (não pode ser enviado)
    ENVIADO = "ENVIADO"  # em lote recebido pelo eSocial, aguardando processamento
    ACEITO = "ACEITO"  # processado com recibo
    REJEITADO = "REJEITADO"  # processado com ocorrências impeditivas
    SUBSTITUIDO = "SUBSTITUIDO"  # regerado antes do envio (o XML antigo fica guardado)
    RETIFICADO = "RETIFICADO"  # aceito, depois corrigido por uma retificação aceita (indRetif=2)
    EXCLUIDO = "EXCLUIDO"  # aceito, depois excluído por um S-3000 aceito


class ESocialEvent(Base):
    __tablename__ = "esocial_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(6))  # S-1000, S-2200, ...
    event_id: Mapped[str] = mapped_column(String(36), unique=True)  # atributo Id do evento
    group: Mapped[int] = mapped_column(Integer)  # 1 tabelas, 2 não periódicos, 3 periódicos
    reference: Mapped[str] = mapped_column(String(120))  # chave de negócio (ex.: "S-2200:emp:12")
    description: Mapped[str] = mapped_column(String(300))
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    period: Mapped[str | None] = mapped_column(String(7))
    environment: Mapped[int] = mapped_column(Integer)
    xml: Mapped[str] = mapped_column(Text)  # XML do evento (assinado quando enviado)
    signed: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[ESocialStatus] = mapped_column(Enum(ESocialStatus, name="esocial_status"))
    errors: Mapped[list] = mapped_column(JSONType, default=list)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("esocial_batches.id"))
    receipt: Mapped[str | None] = mapped_column(String(40))  # nrRecibo
    ref_receipt: Mapped[str | None] = mapped_column(String(40))  # recibo do evento retificado ou excluído (S-3000)
    response_xml: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ESocialBatch(Base):
    __tablename__ = "esocial_batches"
    __table_args__ = (UniqueConstraint("environment", "protocol"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    environment: Mapped[int] = mapped_column(Integer)
    group: Mapped[int] = mapped_column(Integer)
    certificate_id: Mapped[int] = mapped_column(ForeignKey("certificates.id"))
    protocol: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20))  # ENVIADO, PROCESSADO, ERRO
    response_code: Mapped[str | None] = mapped_column(String(10))
    response_message: Mapped[str | None] = mapped_column(String(1000))
    request_xml: Mapped[str] = mapped_column(Text)
    response_xml: Mapped[str | None] = mapped_column(Text)
    last_query_xml: Mapped[str | None] = mapped_column(Text)
    sent_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ESocialDownload(Base):
    """Evento já existente no eSocial, baixado pela consulta oficial ou lido de um arquivo XML, para importação."""

    __tablename__ = "esocial_downloads"
    __table_args__ = (UniqueConstraint("company_id", "event_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    environment: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(10))  # ESOCIAL (download) ou ARQUIVO (XML enviado)
    event_type: Mapped[str] = mapped_column(String(6))
    event_id: Mapped[str] = mapped_column(String(40))
    receipt: Mapped[str | None] = mapped_column(String(40))
    xml: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10))  # BAIXADO, IMPORTADO, IGNORADO, ERRO
    message: Mapped[str | None] = mapped_column(String(500))
    data: Mapped[dict] = mapped_column(JSONType, default=dict)  # resumo lido do evento (CPF, período, nome...)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ESocialImportJob(Base):
    """Busca de eventos no eSocial (consulta de identificadores + download), executada em segundo plano."""

    __tablename__ = "esocial_import_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    status: Mapped[str] = mapped_column(String(12))  # RODANDO, CONCLUIDA, ERRO
    params: Mapped[dict] = mapped_column(JSONType, default=dict)
    progress: Mapped[str | None] = mapped_column(String(300))
    log: Mapped[list] = mapped_column(JSONType, default=list)
    counts: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SstRecord(Base):
    """Dados de saúde e segurança do trabalho informados pelo escritório: CAT (S-2210), ASO (S-2220) e condições
    ambientais (S-2240). Cada registro gera o seu evento; correções depois do envio vão por retificação."""

    __tablename__ = "sst_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)
    kind: Mapped[str] = mapped_column(String(6))  # S-2210, S-2220, S-2240
    date: Mapped[date] = mapped_column(Date)  # data do acidente, do ASO ou do início da condição
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
