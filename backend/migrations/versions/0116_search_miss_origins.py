"""원천이 보낸 못 찾은 코드(ADR 0119).

`search_misses.origins` — 어느 원천(데이터 소스 · 묶음 입력)이 그 코드를 몇 줄로 보냈나,
`search_misses.source_rows` — 그 합. 사람이 못 찾은 말과 같은 줄에 쌓되 횟수(`hits`)와 섞지
않는다. 옛 줄은 빈 값으로 시작한다(사람이 찾은 말뿐이었다).

Revision ID: 0116_search_miss_origins
Revises: 0115_metric_saved_analyses
Create Date: 2026-12-12 02:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0116_search_miss_origins"
down_revision: Union[str, Sequence[str], None] = "0115_metric_saved_analyses"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "search_misses",
        sa.Column(
            "origins",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column(
        "search_misses",
        sa.Column("source_rows", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("search_misses", "source_rows")
    op.drop_column("search_misses", "origins")
