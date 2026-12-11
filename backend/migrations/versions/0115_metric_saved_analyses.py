"""저장한 분석(ADR 0118).

`metric_saved_analyses` — 지표 하나 · 분석 하나 · 그 인자에 붙인 이름. 결과는 저장하지 않는다(열 때마다
그 사람의 눈으로 다시 센다). 새 표만 만든다 — 옛 판으로 되돌려도 이 표를 모를 뿐 그대로 돈다.

Revision ID: 0115_metric_saved_analyses
Revises: 0114_definition_checks
Create Date: 2026-12-09 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0115_metric_saved_analyses"
down_revision: Union[str, Sequence[str], None] = "0114_definition_checks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "metric_saved_analyses",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("metric_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("recipe", sa.String(length=20), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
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
        sa.ForeignKeyConstraint(["metric_id"], ["metric_defs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "metric_id", "owner_id", "name", name="uq_metric_saved_analyses_name"
        ),
    )
    op.create_index(
        "ix_metric_saved_analyses_metric_id", "metric_saved_analyses", ["metric_id"]
    )
    op.create_index("ix_metric_saved_analyses_owner_id", "metric_saved_analyses", ["owner_id"])
    op.create_index(
        "ix_metric_saved_analyses_workspace_id", "metric_saved_analyses", ["workspace_id"]
    )


def downgrade() -> None:
    op.drop_table("metric_saved_analyses")
