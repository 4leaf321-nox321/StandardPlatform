"""데이터 규칙(ADR 0120).

- `data_rules` — 규칙 하나(목록 조건 + 이름 · 근거 · 심각도 · 범위).
- `data_rule_runs` — 확인 한 번(위반 추이 — 지우지 않는다).
- `data_rule_hits` — 지금 위반 중인 객체(확인마다 덮는다).
- `data_rule_watches` — 알림 받기.

새 표만 — 지우는 것도 바꾸는 칸도 없다.

Revision ID: 0118_data_rules
Revises: 0117_saved_analysis_results
Create Date: 2026-12-18 03:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0118_data_rules"
down_revision: Union[str, Sequence[str], None] = "0117_saved_analysis_results"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "data_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("type_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("basis", sa.Text(), server_default="", nullable=False),
        sa.Column("severity", sa.String(length=16), server_default="warning", nullable=False),
        sa.Column(
            "conditions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("rebaseline", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("via", sa.String(length=16), server_default="screen", nullable=False),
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
        sa.ForeignKeyConstraint(["type_id"], ["object_types.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_data_rules_type_id"), "data_rules", ["type_id"], unique=False)
    op.create_index(
        op.f("ix_data_rules_workspace_id"), "data_rules", ["workspace_id"], unique=False
    )

    op.create_table(
        "data_rule_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reason", sa.String(length=16), server_default="timer", nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("total", sa.Integer(), nullable=True),
        sa.Column("new", sa.Integer(), nullable=True),
        sa.Column("gone", sa.Integer(), nullable=True),
        sa.Column("baseline", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("seconds", sa.Float(), nullable=True),
        sa.Column("message", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["rule_id"], ["data_rules.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_data_rule_runs_rule_started",
        "data_rule_runs",
        ["rule_id", "started_at"],
        unique=False,
    )

    op.create_table(
        "data_rule_hits",
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["rule_id"], ["data_rules.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["object_id"], ["objects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("rule_id", "object_id"),
    )
    op.create_index("ix_data_rule_hits_object", "data_rule_hits", ["object_id"], unique=False)

    op.create_table(
        "data_rule_watches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["rule_id"], ["data_rules.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("rule_id", "user_id", name="uq_data_rule_watches_pair"),
    )
    op.create_index(
        op.f("ix_data_rule_watches_rule_id"), "data_rule_watches", ["rule_id"], unique=False
    )
    op.create_index(
        op.f("ix_data_rule_watches_user_id"), "data_rule_watches", ["user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_data_rule_watches_user_id"), table_name="data_rule_watches")
    op.drop_index(op.f("ix_data_rule_watches_rule_id"), table_name="data_rule_watches")
    op.drop_table("data_rule_watches")
    op.drop_index("ix_data_rule_hits_object", table_name="data_rule_hits")
    op.drop_table("data_rule_hits")
    op.drop_index("ix_data_rule_runs_rule_started", table_name="data_rule_runs")
    op.drop_table("data_rule_runs")
    op.drop_index(op.f("ix_data_rules_workspace_id"), table_name="data_rules")
    op.drop_index(op.f("ix_data_rules_type_id"), table_name="data_rules")
    op.drop_table("data_rules")
