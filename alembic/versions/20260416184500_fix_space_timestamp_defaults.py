"""fix space and space_images timestamp defaults

Revision ID: 9c3c6d1a7b21
Revises: 20260414170000
Create Date: 2026-04-16 18:45:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "9c3c6d1a7b21"
down_revision: Union[str, Sequence[str], None] = "20260414170000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column(
        "spaces",
        "created_at",
        existing_type=sa.DateTime(),
        nullable=False,
        server_default=sa.text("now()"),
    )
    op.alter_column(
        "spaces",
        "updated_at",
        existing_type=sa.DateTime(),
        nullable=False,
        server_default=sa.text("now()"),
    )
    op.alter_column(
        "space_images",
        "created_at",
        existing_type=sa.DateTime(),
        nullable=False,
        server_default=sa.text("now()"),
    )
    op.alter_column(
        "space_images",
        "updated_at",
        existing_type=sa.DateTime(),
        nullable=False,
        server_default=sa.text("now()"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column(
        "space_images",
        "updated_at",
        existing_type=sa.DateTime(),
        nullable=False,
        server_default=None,
    )
    op.alter_column(
        "space_images",
        "created_at",
        existing_type=sa.DateTime(),
        nullable=False,
        server_default=None,
    )
    op.alter_column(
        "spaces",
        "updated_at",
        existing_type=sa.DateTime(),
        nullable=False,
        server_default=None,
    )
    op.alter_column(
        "spaces",
        "created_at",
        existing_type=sa.DateTime(),
        nullable=False,
        server_default=None,
    )

