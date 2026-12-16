"""Documentos fiscais: NFS-e (Ambiente de Dados Nacional), NF-e/NFC-e e apoio ao Fator R do Simples Nacional."""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, func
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
    # Contabilização: PENDENTE, LANCADA, ERRO, ESTORNADA, ATENCAO (cancelada com baixa), NAO_SE_APLICA, IGNORADA
    contab_status: Mapped[str] = mapped_column(String(14), default="PENDENTE", server_default="PENDENTE")
    contab_message: Mapped[str | None] = mapped_column(String(500))
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"))
    title_id: Mapped[int | None] = mapped_column(ForeignKey("titles.id"))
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


class NfseEmitConfig(Base):
    """Emissão de NFS-e pela API do Sistema Nacional (SEFIN Nacional): dados do prestador e padrões do serviço."""

    __tablename__ = "nfse_emit_configs"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    environment: Mapped[int] = mapped_column(Integer, default=2)  # 1 produção, 2 produção restrita
    certificate_id: Mapped[int | None] = mapped_column(ForeignKey("certificates.id"))
    versao: Mapped[str] = mapped_column(String(4), default="1.01")
    serie: Mapped[str] = mapped_column(String(5), default="1")
    next_number: Mapped[int] = mapped_column(BigInteger, default=1)
    op_simp_nac: Mapped[str | None] = mapped_column(String(1))  # 1 não optante, 2 MEI, 3 ME/EPP
    reg_ap_trib_sn: Mapped[str | None] = mapped_column(String(1))
    reg_esp_trib: Mapped[str] = mapped_column(String(1), default="0")
    c_trib_nac: Mapped[str | None] = mapped_column(String(6))  # código de tributação nacional padrão
    c_trib_mun: Mapped[str | None] = mapped_column(String(3))
    c_nbs: Mapped[str | None] = mapped_column(String(9))
    descricao: Mapped[str | None] = mapped_column(String(2000))  # descrição padrão do serviço
    aliquota: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))  # alíquota do ISSQN (quando o município exige)
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class NfseEmission(Base):
    """DPS transmitida à SEFIN Nacional e o resultado (NFS-e autorizada, rejeição ou falha de comunicação)."""

    __tablename__ = "nfse_emissions"
    __table_args__ = (UniqueConstraint("company_id", "environment", "serie", "numero"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    environment: Mapped[int] = mapped_column(Integer)
    certificate_id: Mapped[int | None] = mapped_column(ForeignKey("certificates.id"))
    serie: Mapped[str] = mapped_column(String(5))
    numero: Mapped[int] = mapped_column(BigInteger)
    dps_id: Mapped[str] = mapped_column(String(45), unique=True)
    status: Mapped[str] = mapped_column(String(12))  # AUTORIZADA, REJEITADA, ERRO (sem resposta), CANCELADA
    competencia: Mapped[date] = mapped_column(Date)
    valor: Mapped[Decimal] = mapped_column(Money)
    tomador_doc: Mapped[str | None] = mapped_column(String(14))
    tomador_nome: Mapped[str | None] = mapped_column(String(300))
    descricao: Mapped[str] = mapped_column(String(2000))
    dps_xml: Mapped[str] = mapped_column(Text)
    chave: Mapped[str | None] = mapped_column(String(50))
    nfse_document_id: Mapped[int | None] = mapped_column(ForeignKey("nfse_documents.id"))
    messages: Mapped[list] = mapped_column(JSONType, default=list)  # erros e alertas devolvidos
    response: Mapped[str | None] = mapped_column(Text)
    cancel_xml: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class NfeDocument(Base):
    """NF-e (modelo 55) ou NFC-e (modelo 65) da empresa: entradas e saídas, guardadas uma vez por chave de acesso.

    Vem de arquivo XML (qualquer nota) ou da distribuição da SEFAZ (NFeDistribuicaoDFe, só as notas em que a empresa é
    destinatária, transportadora ou autorizada). Pela SEFAZ a nota chega primeiro como resumo (completo = False) e o XML
    completo só vem depois da manifestação do destinatário (ciência da operação, por exemplo).
    """

    __tablename__ = "nfe_documents"
    __table_args__ = (UniqueConstraint("company_id", "chave"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    chave: Mapped[str] = mapped_column(String(44))
    modelo: Mapped[str] = mapped_column(String(2))  # 55 NF-e, 65 NFC-e
    direcao: Mapped[str] = mapped_column(String(8))  # ENTRADA, SAIDA, TERCEIRO (transporte ou autorizado no XML)
    tp_nf: Mapped[str | None] = mapped_column(String(1))  # 0 entrada, 1 saída (do ponto de vista do emitente)
    origem: Mapped[str] = mapped_column(String(10))  # SEFAZ ou ARQUIVO
    completo: Mapped[bool] = mapped_column(Boolean, default=True)  # False: só o resumo da SEFAZ (resNFe)
    nsu: Mapped[int | None] = mapped_column(BigInteger)
    numero: Mapped[str | None] = mapped_column(String(9))
    serie: Mapped[str | None] = mapped_column(String(3))
    emissao: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_es: Mapped[date | None] = mapped_column(Date, index=True)  # data da emissão (filtro por período)
    natureza: Mapped[str | None] = mapped_column(String(60))
    emitente_doc: Mapped[str | None] = mapped_column(String(14))
    emitente_nome: Mapped[str | None] = mapped_column(String(200))
    emitente_uf: Mapped[str | None] = mapped_column(String(2))
    destinatario_doc: Mapped[str | None] = mapped_column(String(14))
    destinatario_nome: Mapped[str | None] = mapped_column(String(200))
    valor_total: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    valor_produtos: Mapped[Decimal | None] = mapped_column(Money)
    valor_desconto: Mapped[Decimal | None] = mapped_column(Money)
    valor_frete: Mapped[Decimal | None] = mapped_column(Money)
    valor_icms: Mapped[Decimal | None] = mapped_column(Money)
    valor_icms_st: Mapped[Decimal | None] = mapped_column(Money)
    valor_ipi: Mapped[Decimal | None] = mapped_column(Money)
    valor_pis: Mapped[Decimal | None] = mapped_column(Money)
    valor_cofins: Mapped[Decimal | None] = mapped_column(Money)
    cfops: Mapped[list] = mapped_column(JSONType, default=list)
    protocolo: Mapped[str | None] = mapped_column(String(20))
    situacao: Mapped[str] = mapped_column(String(14), default="AUTORIZADA")  # AUTORIZADA, CANCELADA, DENEGADA, SEM_PROTOCOLO
    manifestacao: Mapped[str | None] = mapped_column(String(14))  # CIENCIA, CONFIRMADA, DESCONHECIDA, NAO_REALIZADA
    eventos: Mapped[list] = mapped_column(JSONType, default=list)
    xml: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NfeSync(Base):
    """Distribuição de DF-e da SEFAZ (Ambiente Nacional) para uma empresa: último NSU lido e espera obrigatória."""

    __tablename__ = "nfe_syncs"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    environment: Mapped[int] = mapped_column(Integer, default=1)  # 1 produção, 2 homologação
    certificate_id: Mapped[int | None] = mapped_column(ForeignKey("certificates.id"))
    ult_nsu: Mapped[int] = mapped_column(BigInteger, default=0)
    max_nsu: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(12), default="NUNCA")  # NUNCA, OK, ERRO, AGUARDANDO
    message: Mapped[str | None] = mapped_column(String(500))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_allowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict] = mapped_column(JSONType, default=dict)  # log, eventos sem nota, consultas por chave na última hora
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
