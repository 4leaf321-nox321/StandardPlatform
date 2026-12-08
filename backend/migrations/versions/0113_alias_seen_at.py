"""외부 식별자를 그 원천이 마지막으로 보낸 때(ADR 0116).

`object_aliases.seen_at` — `source:<slug>` 별칭(외부 식별자)에만 쓴다. 동기화가 그 행을 받을
때마다(안 바뀐 행도) 적는다. 객체의 `updated_at` 은 그대로 둔다 — 그것을 밀면 안 바뀐 행이
코어 창구 · 지표 증분에 「바뀌었다」 로 다시 나간다.

옛 줄은 비어서 시작한다(이 판 전에 받은 때는 알 수 없다 — 다음 동기화가 채운다).

Revision ID: 0113_alias_seen_at
Revises: 0112_ai_usage_channels
Create Date: 2026-12-07 18:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0113_alias_seen_at"
down_revision: Union[str, Sequence[str], None] = "0112_ai_usage_channels"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "object_aliases",
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("object_aliases", "seen_at")
