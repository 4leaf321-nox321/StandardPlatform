"""남긴 결과에 남긴 사람의 열람 제한(ADR 0119 · 0112).

- `metric_analysis_results.view_limits` — 남긴 사람에게 걸리던 열람 제한(가린 타입 · 값 규칙 ·
  가린 칸 · 객체를 가리는 규칙이면 소속 부서). 남긴 결과는 그 사람의 눈으로 이름 · 조합을
  풀었으므로, 남긴 사람이 보던 것을 다 보는 사람에게만 연다.

칸 하나를 더할 뿐 지우는 것은 없다. 있던 줄은 NULL(누구의 눈인지 모름)로 남아 열람 제한이
하나도 안 걸리는 사람에게만 열린다 — 규칙이 없는 설치(기본)에서는 누구에게나 그대로다.

Revision ID: 0123_kept_result_limits
Revises: 0122_login_throttles
Create Date: 2026-12-19 18:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0123_kept_result_limits"
down_revision: Union[str, Sequence[str], None] = "0122_login_throttles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "metric_analysis_results",
        sa.Column("view_limits", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("metric_analysis_results", "view_limits")
