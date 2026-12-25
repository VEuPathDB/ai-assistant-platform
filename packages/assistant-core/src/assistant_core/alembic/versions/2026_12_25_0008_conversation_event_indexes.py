"""Add composite and partial indexes for conversation_events hot queries.

Revision ID: 2026_12_25_0008
Revises: 2026_12_01_0007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2026_12_25_0008"
down_revision: str | Sequence[str] | None = "2026_12_01_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CREATES: tuple[str, ...] = ()


def upgrade() -> None:
    op.create_index(
        "ix_conversation_events_conv_id_chat",
        "conversation_events",
        ["conversation_id", "id"],
        postgresql_where=sa.text("task_id IS NULL"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_conversation_events_conv_emitted",
        "conversation_events",
        ["conversation_id", "emitted_at"],
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_conversation_events_conv_emitted",
        table_name="conversation_events",
        if_exists=True,
    )
    op.drop_index(
        "ix_conversation_events_conv_id_chat",
        table_name="conversation_events",
        if_exists=True,
    )
