"""정의 · 지표의 검증(ADR 0118).

`definition_checks` — 사람이 타입 · 지표의 뜻을 확인한 때의 지문 · 근거 · 확인한 사람. 대상마다 한
줄이고, 상태(검증됨 · 검증 뒤 바뀜)는 저장하지 않고 읽을 때 지금 지문과 견준다. 새 표만 만든다 —
옛 판으로 되돌려도 이 표를 모를 뿐 그대로 돈다.

Revision ID: 0114_definition_checks
Revises: 0113_alias_seen_at
Create Date: 2026-12-09 10:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0114_definition_checks"
down_revision: Union[str, Sequence[str], None] = "0113_alias_seen_at"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "definition_checks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("checked_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "checked_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["checked_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "target_id", name="uq_definition_checks_target"),
    )


def downgrade() -> None:
    op.drop_table("definition_checks")
