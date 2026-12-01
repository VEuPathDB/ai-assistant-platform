"""Clear the placeholder name a thread stored when its creator named none.

Revision ID: 2026_12_01_0007
Revises: 2026_11_07_0006
"""

from collections.abc import Sequence

from alembic import op

revision: str = "2026_12_01_0007"
down_revision: str | Sequence[str] | None = "2026_11_07_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CREATES: tuple[str, ...] = ()


def upgrade() -> None:
    op.execute(
        "UPDATE conversations SET name = '' "
        "WHERE name ~ '^New Conversation( \\([0-9]+\\))?$'"
    )


def downgrade() -> None:
    pass
