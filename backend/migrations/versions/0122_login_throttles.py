"""로그인 시도 제한(ADR 0123 — 2026-12-19 점검 B2 · B8).

- `login_throttles` — 입력한 아이디마다 잇단 실패 수와 다음 시도를 받지 않는 때까지.

로그인 실패를 계정 행(`users.failed_logins`)에 세고 그 요청의 스레드를 재워 늦추던 것을, 입력한
아이디(계정이 있든 없든)마다 이 표에 세고 막는 동안의 시도를 곧바로 429 로 돌려보내는 것으로
바꾼다. 새 표만 — `users.failed_logins` · `last_failed_login_at` 은 지우지 않는다(더는 쓰지 않을 뿐
이라 0.4.124 까지의 판으로 되돌려도 그대로 돈다). 줄은 길어야 마지막 실패 + 창(기본 15분) 산다.

Revision ID: 0122_login_throttles
Revises: 0121_document_names
Create Date: 2026-12-19 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0122_login_throttles"
down_revision: Union[str, Sequence[str], None] = "0121_document_names"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "login_throttles",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_login_throttles")),
    )
    op.create_index(
        op.f("ix_login_throttles_expires_at"),
        "login_throttles",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    # 지워도 잃는 것이 없다 — 줄은 길어야 마지막 실패 + 창(기본 15분) 산다.
    op.drop_index(op.f("ix_login_throttles_expires_at"), table_name="login_throttles")
    op.drop_table("login_throttles")
