"""남긴 결과 · 저장한 분석의 홈 자리 · 저장한 분석에서 만든 경보(ADR 0119).

- `metric_analysis_results` — 저장한 분석을 그때 센 답 그대로(새 표).
- `metric_saved_analyses.home_order` — 부서 홈의 자리(NULL 이면 홈에 없다).
- `metric_alerts.saved_id` — 어느 저장한 분석에서 만든 경보인가(지우면 비워진다).

지우는 것은 없다 — 더하기만.

Revision ID: 0117_saved_analysis_results
Revises: 0116_search_miss_origins
Create Date: 2026-12-12 03:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0117_saved_analysis_results"
down_revision: Union[str, Sequence[str], None] = "0116_search_miss_origins"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "metric_analysis_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("saved_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("note", sa.Text(), server_default="", nullable=False),
        sa.Column("recipe", sa.String(length=20), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("scope", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["saved_id"], ["metric_saved_analyses.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_metric_analysis_results_saved_id"),
        "metric_analysis_results",
        ["saved_id"],
        unique=False,
    )
    op.add_column(
        "metric_saved_analyses", sa.Column("home_order", sa.Integer(), nullable=True)
    )
    op.add_column(
        "metric_alerts",
        sa.Column("saved_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        op.f("ix_metric_alerts_saved_id"), "metric_alerts", ["saved_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_metric_alerts_saved_id_metric_saved_analyses"),
        "metric_alerts",
        "metric_saved_analyses",
        ["saved_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_metric_alerts_saved_id_metric_saved_analyses"),
        "metric_alerts",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_metric_alerts_saved_id"), table_name="metric_alerts")
    op.drop_column("metric_alerts", "saved_id")
    op.drop_column("metric_saved_analyses", "home_order")
    op.drop_index(
        op.f("ix_metric_analysis_results_saved_id"), table_name="metric_analysis_results"
    )
    op.drop_table("metric_analysis_results")
