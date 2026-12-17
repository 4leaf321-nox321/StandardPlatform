"""상태 흐름(ADR 0121 1단계).

- `state_flows` — 흐름 하나(선택 속성 하나의 걸음 · 처음 값 · 방식).
- `state_flow_changes` — 흐름이 있는 속성의 값 변경 하나(흐름 안 · 밖, 길, 사람).

새 표만 — 지우는 것도 바꾸는 칸도 없다. 흐름을 정하지 않으면 두 표는 비어 있고, 쓰기는
그대로다.

Revision ID: 0119_state_flows
Revises: 0118_data_rules
Create Date: 2026-12-18 08:10:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0119_state_flows"
down_revision: Union[str, Sequence[str], None] = "0118_data_rules"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "state_flows",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("type_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("property_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mode", sa.String(length=10), server_default="warn", nullable=False),
        sa.Column(
            "mode_since",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "steps",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "initial",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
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
            name=op.f("fk_state_flows_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["property_id"],
            ["property_defs.id"],
            name=op.f("fk_state_flows_property_id_property_defs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_state_flows_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_state_flows")),
        sa.UniqueConstraint("property_id", name="uq_state_flows_property"),
    )
    op.create_index(op.f("ix_state_flows_type_id"), "state_flows", ["type_id"], unique=False)
    op.create_table(
        "state_flow_changes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("flow_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_value", sa.Text(), nullable=True),
        sa.Column("to_value", sa.Text(), nullable=True),
        sa.Column("on_flow", sa.Boolean(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=True),
        sa.Column("path", sa.String(length=20), nullable=False),
        sa.Column("by_token", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_label", sa.String(length=200), server_default="", nullable=False),
        sa.Column("override_reason", sa.Text(), nullable=True),
        sa.Column("action_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_state_flow_changes_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["flow_id"],
            ["state_flows.id"],
            name=op.f("fk_state_flow_changes_flow_id_state_flows"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_state_flow_changes_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_state_flow_changes")),
    )
    op.create_index(
        "ix_state_flow_changes_flow", "state_flow_changes", ["flow_id", "at"], unique=False
    )
    op.create_index(
        "ix_state_flow_changes_object", "state_flow_changes", ["object_id", "at"], unique=False
    )
    op.create_index(
        "ix_state_flow_changes_off",
        "state_flow_changes",
        ["flow_id", "at"],
        unique=False,
        postgresql_where=sa.text("NOT on_flow"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_state_flow_changes_off",
        table_name="state_flow_changes",
        postgresql_where=sa.text("NOT on_flow"),
    )
    op.drop_index("ix_state_flow_changes_object", table_name="state_flow_changes")
    op.drop_index("ix_state_flow_changes_flow", table_name="state_flow_changes")
    op.drop_table("state_flow_changes")
    op.drop_index(op.f("ix_state_flows_type_id"), table_name="state_flows")
    op.drop_table("state_flows")
