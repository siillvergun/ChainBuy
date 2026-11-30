"""proposals: 목표 수량·모집 기간(일) → 최소 참여 인원·마감 시각

Revision ID: c3d4e5f6a7b8
Revises: b7c1d2e3f4a5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, Sequence[str], None] = "b7c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("proposals", "target_qty", new_column_name="min_participants")
    op.add_column("proposals", sa.Column("deadline", sa.BigInteger(), nullable=True))
    # 기존 제안: 제안한 시각(ms) + 모집 기간(일)을 마감 시각(초)으로 옮긴다
    op.execute("UPDATE proposals SET deadline = created_at / 1000 + days * 86400")
    op.alter_column("proposals", "deadline", nullable=False)
    op.drop_column("proposals", "days")


def downgrade() -> None:
    op.add_column("proposals", sa.Column("days", sa.Integer(), nullable=True))
    op.execute("UPDATE proposals SET days = GREATEST(1, (deadline - created_at / 1000) / 86400)")
    op.alter_column("proposals", "days", nullable=False)
    op.drop_column("proposals", "deadline")
    op.alter_column("proposals", "min_participants", new_column_name="target_qty")
