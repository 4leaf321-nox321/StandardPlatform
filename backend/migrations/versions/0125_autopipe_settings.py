"""자동 파이프라인 설정 한 행(ADR 0124).

- `autopipe_settings` — 과제 타입 · 개발 단계 칸 · 낱말 대응표 · 해시에 넣을 칸 · 결과 타입 ·
  결과 → 과제 관계. 서버 화면 「자동 파이프라인」 이 고친다. 행이 없으면 아무것도 정하지 않은
  것이다(도구가 `infra` 로 답한다).

새 표 하나를 만들 뿐 지우는 것은 없다. 타입을 지우면 그 칸은 비운다(`SET NULL`).

Revision ID: 0125_autopipe_settings
Revises: 0124_label_norm_index
Create Date: 2026-12-20 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0125_autopipe_settings"
down_revision: Union[str, Sequence[str], None] = "0124_label_norm_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "autopipe_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_type_id", sa.UUID(), nullable=True),
        sa.Column("revision_key", sa.String(length=48), server_default="", nullable=False),
        sa.Column(
            "revision_map",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "input_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("result_type_id", sa.UUID(), nullable=True),
        sa.Column("relation_slug", sa.String(length=32), server_default="", nullable=False),
        sa.Column("updated_by_id", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_type_id"], ["object_types.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["result_type_id"], ["object_types.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("autopipe_settings")
