"""AI 활용 현황을 잴 칸(ADR 0115).

- `jobs.actor_client` · `jobs.actor_token` — 작업을 넣은 요청의 통로(키트 · MCP · 화면)와 토큰
  이름. 워커가 작업을 돌릴 때 되살려, 작업 안에서 남는 감사 기록에도 통로가 남는다(예전에는
  워커의 기록이 모두 통로 없음이라 키트의 묶음 적재와 화면의 파일 올리기가 갈리지 않았다).
- `review_decisions.origin` — 검토함 결정의 출처(관계 제안의 `origin`, 별칭 후보가 이름 ·
  뜻 가운데 어느 쪽으로 찾혔나). 「AI 가 낸 제안을 사람이 얼마나 받아들였나」 를 출처마다 센다.

옛 줄은 비어서 시작한다(옛 작업 · 결정의 통로 · 출처는 알 수 없다).

Revision ID: 0112_ai_usage_channels
Revises: 0111_view_restrictions
Create Date: 2026-12-07 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0112_ai_usage_channels"
down_revision: Union[str, Sequence[str], None] = "0111_view_restrictions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("actor_client", sa.String(length=40), nullable=True))
    op.add_column("jobs", sa.Column("actor_token", sa.String(length=100), nullable=True))
    op.add_column(
        "review_decisions",
        sa.Column("origin", sa.String(length=20), server_default="", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("review_decisions", "origin")
    op.drop_column("jobs", "actor_token")
    op.drop_column("jobs", "actor_client")
