"""contabilizacao das NFS-e importadas

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-06 21:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('nfse_documents', sa.Column('contab_status', sa.String(length=14), nullable=False, server_default='PENDENTE'))
    op.add_column('nfse_documents', sa.Column('contab_message', sa.String(length=500), nullable=True))
    op.add_column('nfse_documents', sa.Column('entry_id', sa.Integer(), nullable=True))
    op.add_column('nfse_documents', sa.Column('title_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_nfse_documents_entry', 'nfse_documents', 'journal_entries', ['entry_id'], ['id'])
    op.create_foreign_key('fk_nfse_documents_title', 'nfse_documents', 'titles', ['title_id'], ['id'])
    # Notas importadas antes da contabilização automática: ficam pendentes para o usuário decidir (a receita delas pode
    # já ter sido lançada pelos extratos bancários).
    op.execute("UPDATE nfse_documents SET contab_status = 'NAO_SE_APLICA' WHERE direcao = 'TERCEIRO' OR situacao <> 'NORMAL'")
    op.execute("UPDATE nfse_documents SET contab_message = 'Importada antes da contabilização automática.' "
               "WHERE contab_status = 'PENDENTE'")
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE entry_origin ADD VALUE IF NOT EXISTS 'FISCAL'")


def downgrade() -> None:
    op.drop_constraint('fk_nfse_documents_title', 'nfse_documents', type_='foreignkey')
    op.drop_constraint('fk_nfse_documents_entry', 'nfse_documents', type_='foreignkey')
    op.drop_column('nfse_documents', 'title_id')
    op.drop_column('nfse_documents', 'entry_id')
    op.drop_column('nfse_documents', 'contab_message')
    op.drop_column('nfse_documents', 'contab_status')
