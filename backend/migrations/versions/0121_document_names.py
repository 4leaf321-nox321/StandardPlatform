"""문서 속 이름(ADR 0122).

- `mention_targets` — 켠 타입(어느 축 타입의 어떤 이름을 문서에서 찾나).
- `document_name_links` — 찾은 이름 하나(확인 전 · 연결 · 아님).
- `document_name_scans` — 문서마다 찾아 본 판.

새 표만 — 지우는 것도 바꾸는 칸도 없다. 아무 타입도 켜지 않으면 세 표는 비어 있고, 문서
저장 · 링크 언급은 그대로다.

Revision ID: 0121_document_names
Revises: 0120_object_actions
Create Date: 2026-12-19 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0121_document_names"
down_revision: Union[str, Sequence[str], None] = "0120_object_actions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mention_targets",
        sa.Column("type_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "names",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default='["key", "label", "alias"]',
            nullable=False,
        ),
        sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["type_id"],
            ["object_types.id"],
            name=op.f("fk_mention_targets_type_id_object_types"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["users.id"],
            name=op.f("fk_mention_targets_updated_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("type_id", name=op.f("pk_mention_targets")),
    )
    op.create_table(
        "document_name_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=12), server_default="open", nullable=False),
        sa.Column("present", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "surfaces",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("snippet", sa.Text(), server_default="", nullable=False),
        sa.Column("matched", sa.String(length=12), server_default="label", nullable=False),
        sa.Column(
            "rivals",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("revision", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "found_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["decided_by_id"],
            ["users.id"],
            name=op.f("fk_document_name_links_decided_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_document_name_links_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_id"],
            ["objects.id"],
            name=op.f("fk_document_name_links_target_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_name_links")),
        sa.UniqueConstraint("object_id", "key", "target_id", name="uq_document_name_links"),
    )
    op.create_index(
        "ix_document_name_links_document",
        "document_name_links",
        ["object_id", "key"],
        unique=False,
    )
    op.create_index(
        "ix_document_name_links_target",
        "document_name_links",
        ["target_id", "status"],
        unique=False,
    )
    op.create_table(
        "document_name_scans",
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "scanned_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("found", sa.Integer(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(
            ["object_id"],
            ["objects.id"],
            name=op.f("fk_document_name_scans_object_id_objects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("object_id", "key", name=op.f("pk_document_name_scans")),
    )
    op.create_index(
        "ix_document_name_scans_scanned",
        "document_name_scans",
        ["scanned_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_document_name_scans_scanned", table_name="document_name_scans")
    op.drop_table("document_name_scans")
    op.drop_index("ix_document_name_links_target", table_name="document_name_links")
    op.drop_index("ix_document_name_links_document", table_name="document_name_links")
    op.drop_table("document_name_links")
    op.drop_table("mention_targets")
