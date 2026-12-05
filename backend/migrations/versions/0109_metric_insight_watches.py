"""눈여겨볼 것 알림 받기(ADR 0109).

사람 하나 · 지표 하나 — 그 지표의 훑기에서 새 결론이 서면 훑기 한 번에 한 통 알린다. 새 표라 비어서
시작한다.

Revision ID: 0109_metric_insight_watches
Revises: 0108_idempotency_keys
Create Date: 2026-12-06 09:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0109_metric_insight_watches"
down_revision: Union[str, Sequence[str], None] = "0108_idempotency_keys"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "metric_insight_watches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("metric_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["metric_id"],
            ["metric_defs.id"],
            name=op.f("fk_metric_insight_watches_metric_id_metric_defs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_metric_insight_watches_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_metric_insight_watches")),
        sa.UniqueConstraint("metric_id", "user_id", name="uq_metric_insight_watches_pair"),
    )
    op.create_index(
        op.f("ix_metric_insight_watches_metric_id"),
        "metric_insight_watches",
        ["metric_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_metric_insight_watches_user_id"),
        "metric_insight_watches",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_metric_insight_watches_user_id"), table_name="metric_insight_watches"
    )
    op.drop_index(
        op.f("ix_metric_insight_watches_metric_id"), table_name="metric_insight_watches"
    )
    op.drop_table("metric_insight_watches")
