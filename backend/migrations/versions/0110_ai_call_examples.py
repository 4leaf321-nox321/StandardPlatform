"""검증된 호출 예시(ADR 0111).

사람이 맞다고 한 「질문 → MCP 호출」 — 비슷한 질문에 예시로 돌려준다. 새 표라 비어서 시작한다.

Revision ID: 0110_ai_call_examples
Revises: 0109_metric_insight_watches
Create Date: 2026-12-06 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0110_ai_call_examples"
down_revision: Union[str, Sequence[str], None] = "0109_metric_insight_watches"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ai_call_examples",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("question_key", sa.Text(), nullable=False),
        sa.Column("calls", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("vector", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("vector_model", sa.String(length=200), nullable=True),
        sa.Column("saved_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "saved_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["saved_by_id"],
            ["users.id"],
            name=op.f("fk_ai_call_examples_saved_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_call_examples")),
        sa.UniqueConstraint("question_key", name=op.f("uq_ai_call_examples_question_key")),
    )


def downgrade() -> None:
    op.drop_table("ai_call_examples")
