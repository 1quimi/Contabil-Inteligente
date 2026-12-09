"""certificado e-CNPJ ligado à empresa do próprio CNPJ

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-09 04:20:00

"""
from typing import Sequence, Union

from alembic import op

revision: str = '0011'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # e-CNPJ cadastrado com outra empresa selecionada passa para a empresa do próprio CNPJ (mesmo escritório).
    op.execute("""
        UPDATE certificates c SET company_id = co.id
          FROM companies co
         WHERE co.office_id = c.office_id AND co.cnpj = c.holder_doc
           AND c.company_id IS NOT NULL AND c.company_id <> co.id
    """)


def downgrade() -> None:
    pass
