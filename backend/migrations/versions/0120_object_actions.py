"""행동(ADR 0121 2단계).

- `object_actions` — 행동 하나(입력 · 실행할 수 있을 때 · 효과 · 실행 뒤 확인).
- `object_action_runs` — 실행 하나(누가 · 어느 객체에 · 입력 · 결과).

새 표만 — 지우는 것도 바꾸는 칸도 없다. 행동을 정하지 않으면 두 표는 비어 있고, 쓰기는
그대로다.

Revision ID: 0120_object_actions
Revises: 0119_state_flows
Create Date: 2026-12-18 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0120_object_actions"
down_revision: Union[str, Sequence[str], None] = "0119_state_flows"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "object_actions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("type_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("run_by", sa.String(length=10), server_default="editors", nullable=False),
        sa.Column(
            "conditions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "inputs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "effects",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "check_rule_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("sort", sa.Integer(), server_default="0", nullable=False),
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
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_object_actions_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_object_actions_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_actions")),
        sa.UniqueConstraint("type_id", "key", name="uq_object_actions_type_key"),
        sa.UniqueConstraint("type_id", "label", name="uq_object_actions_type_label"),
    )
    op.create_index(
        op.f("ix_object_actions_type_id"), "object_actions", ["type_id"], unique=False
    )
    op.create_table(
        "object_action_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action_key", sa.String(length=64), nullable=False),
        sa.Column("action_label", sa.String(length=200), nullable=False),
        sa.Column("type_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_label", sa.String(length=200), server_default="", nullable=False),
        sa.Column("via", sa.String(length=10), server_default="screen", nullable=False),
        sa.Column(
            "inputs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "result",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["action_id"],
            ["object_actions.id"],
            name=op.f("fk_object_action_runs_action_id_object_actions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_object_action_runs_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_object_action_runs_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_object_action_runs_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_object_action_runs")),
    )
    op.create_index(
        "ix_object_action_runs_action",
        "object_action_runs",
        ["action_id", "at"],
        unique=False,
    )
    op.create_index(
        "ix_object_action_runs_object",
        "object_action_runs",
        ["object_id", "at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_object_action_runs_object", table_name="object_action_runs")
    op.drop_index("ix_object_action_runs_action", table_name="object_action_runs")
    op.drop_table("object_action_runs")
    op.drop_index(op.f("ix_object_actions_type_id"), table_name="object_actions")
    op.drop_table("object_actions")
