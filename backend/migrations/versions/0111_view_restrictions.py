"""온톨로지 기준 열람 제한(ADR 0112).

타입 · 값 · 칸 규칙 — 정한 부서의 구성원과 시스템 관리자만 본다. 새 표라 비어서 시작하고, 규칙이
없으면 아무것도 바뀌지 않는다.

Revision ID: 0111_view_restrictions
Revises: 0110_ai_call_examples
Create Date: 2026-12-06 18:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0111_view_restrictions"
down_revision: Union[str, Sequence[str], None] = "0110_ai_call_examples"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "view_restrictions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("type_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("key", sa.String(length=48), server_default="", nullable=False),
        sa.Column(
            "values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "workspace_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("note", sa.String(length=300), server_default="", nullable=False),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('type', 'row', 'field')", name=op.f("ck_view_restrictions_kind")
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_view_restrictions_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_view_restrictions_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_view_restrictions")),
    )
    op.create_index(
        op.f("ix_view_restrictions_type_id"), "view_restrictions", ["type_id"], unique=False
    )
    op.create_index(
        "uq_view_restrictions_type",
        "view_restrictions",
        ["type_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'type'"),
    )
    op.create_index(
        "uq_view_restrictions_field",
        "view_restrictions",
        ["type_id", "key"],
        unique=True,
        postgresql_where=sa.text("kind = 'field'"),
    )


def downgrade() -> None:
    op.drop_index("uq_view_restrictions_field", table_name="view_restrictions")
    op.drop_index("uq_view_restrictions_type", table_name="view_restrictions")
    op.drop_index(op.f("ix_view_restrictions_type_id"), table_name="view_restrictions")
    op.drop_table("view_restrictions")
