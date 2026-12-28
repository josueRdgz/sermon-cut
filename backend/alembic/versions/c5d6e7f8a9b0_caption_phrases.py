"""per-cut caption phrases for subtitle cue edits

Revision ID: c5d6e7f8a9b0
Revises: b4c5d6e7f8a9
Create Date: 2026-12-28 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "c5d6e7f8a9b0"
down_revision: str | None = "b4c5d6e7f8a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("reel_segments") as batch_op:
        batch_op.add_column(sa.Column("caption_phrases_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("reel_segments") as batch_op:
        batch_op.drop_column("caption_phrases_json")
