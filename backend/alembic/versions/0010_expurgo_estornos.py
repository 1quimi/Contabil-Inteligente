"""expurgo de pares lançamento + estorno

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-07 02:40:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Maior número de lançamento já apagado: a numeração do Diário nunca reaproveita um número.
    op.add_column('companies', sa.Column('last_purged_entry_number', sa.Integer(), nullable=False, server_default='0'))
    from app.db_integrity import PURGE_SQL
    op.execute(PURGE_SQL)


def downgrade() -> None:
    from app.db_integrity import INTEGRITY_SQL, PURGE_DOWN_SQL
    op.execute(PURGE_DOWN_SQL)
    op.execute(INTEGRITY_SQL)
    op.execute("DROP FUNCTION IF EXISTS ci_purge_ok(int, text, int, date)")
    op.drop_column('companies', 'last_purged_entry_number')
