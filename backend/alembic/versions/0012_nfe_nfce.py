"""NF-e e NFC-e de entrada e saída (arquivos XML e distribuição da SEFAZ)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-16 20:30:00

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0012'
down_revision: Union[str, Sequence[str], None] = '0011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')
MONEY = sa.Numeric(precision=18, scale=2)


def upgrade() -> None:
    op.create_table(
        'nfe_documents',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('chave', sa.String(length=44), nullable=False),
        sa.Column('modelo', sa.String(length=2), nullable=False),
        sa.Column('direcao', sa.String(length=8), nullable=False),
        sa.Column('tp_nf', sa.String(length=1), nullable=True),
        sa.Column('origem', sa.String(length=10), nullable=False),
        sa.Column('completo', sa.Boolean(), nullable=False),
        sa.Column('nsu', sa.BigInteger(), nullable=True),
        sa.Column('numero', sa.String(length=9), nullable=True),
        sa.Column('serie', sa.String(length=3), nullable=True),
        sa.Column('emissao', sa.DateTime(timezone=True), nullable=True),
        sa.Column('data_es', sa.Date(), nullable=True),
        sa.Column('natureza', sa.String(length=60), nullable=True),
        sa.Column('emitente_doc', sa.String(length=14), nullable=True),
        sa.Column('emitente_nome', sa.String(length=200), nullable=True),
        sa.Column('emitente_uf', sa.String(length=2), nullable=True),
        sa.Column('destinatario_doc', sa.String(length=14), nullable=True),
        sa.Column('destinatario_nome', sa.String(length=200), nullable=True),
        sa.Column('valor_total', MONEY, nullable=False),
        sa.Column('valor_produtos', MONEY, nullable=True),
        sa.Column('valor_desconto', MONEY, nullable=True),
        sa.Column('valor_frete', MONEY, nullable=True),
        sa.Column('valor_icms', MONEY, nullable=True),
        sa.Column('valor_icms_st', MONEY, nullable=True),
        sa.Column('valor_ipi', MONEY, nullable=True),
        sa.Column('valor_pis', MONEY, nullable=True),
        sa.Column('valor_cofins', MONEY, nullable=True),
        sa.Column('cfops', JSON, nullable=False),
        sa.Column('protocolo', sa.String(length=20), nullable=True),
        sa.Column('situacao', sa.String(length=14), nullable=False),
        sa.Column('manifestacao', sa.String(length=14), nullable=True),
        sa.Column('eventos', JSON, nullable=False),
        sa.Column('xml', sa.Text(), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id']),
        sa.ForeignKeyConstraint(['created_by'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_id', 'chave'),
    )
    op.create_index(op.f('ix_nfe_documents_company_id'), 'nfe_documents', ['company_id'], unique=False)
    op.create_index(op.f('ix_nfe_documents_data_es'), 'nfe_documents', ['data_es'], unique=False)
    op.create_table(
        'nfe_syncs',
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('environment', sa.Integer(), nullable=False),
        sa.Column('certificate_id', sa.Integer(), nullable=True),
        sa.Column('ult_nsu', sa.BigInteger(), nullable=False),
        sa.Column('max_nsu', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('message', sa.String(length=500), nullable=True),
        sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('next_allowed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('data', JSON, nullable=False),
        sa.Column('updated_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['certificate_id'], ['certificates.id']),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id']),
        sa.ForeignKeyConstraint(['updated_by'], ['users.id']),
        sa.PrimaryKeyConstraint('company_id'),
    )


def downgrade() -> None:
    op.drop_table('nfe_syncs')
    op.drop_index(op.f('ix_nfe_documents_data_es'), table_name='nfe_documents')
    op.drop_index(op.f('ix_nfe_documents_company_id'), table_name='nfe_documents')
    op.drop_table('nfe_documents')
