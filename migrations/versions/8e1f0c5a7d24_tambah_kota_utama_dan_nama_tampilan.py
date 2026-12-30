"""tambah kota utama dan nama tampilan di pengguna

Revision ID: 8e1f0c5a7d24
Revises: 4d42b139acb9
Create Date: 2026-12-30 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '8e1f0c5a7d24'
down_revision: Union[str, Sequence[str], None] = '4d42b139acb9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Hanya menambah dua kolom yang boleh kosong; data lama tidak disentuh."""
    op.add_column('pengguna', sa.Column('nama_tampilan', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.add_column('pengguna', sa.Column('wilayah_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_pengguna_wilayah', 'pengguna', 'wilayah', ['wilayah_id'], ['id'])


def downgrade() -> None:
    op.drop_constraint('fk_pengguna_wilayah', 'pengguna', type_='foreignkey')
    op.drop_column('pengguna', 'wilayah_id')
    op.drop_column('pengguna', 'nama_tampilan')
