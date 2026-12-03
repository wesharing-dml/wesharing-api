"""fix characteristics schema

Revision ID: fix_characteristics_schema  
Revises: 8c7a8b0aecdf
Create Date: 2025-08-18 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'fix_characteristics_schema'
down_revision: Union[str, Sequence[str], None] = '8c7a8b0aecdf'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Alter category column to use existing characteristic_category enum
    op.execute("ALTER TABLE characteristics ALTER COLUMN category TYPE characteristic_category USING category::characteristic_category")
    
    # Alter description column to be nullable
    op.alter_column('characteristics', 'description', nullable=True)


def downgrade() -> None:
    """Downgrade schema."""
    # Revert description column to be not nullable  
    op.alter_column('characteristics', 'description', nullable=False)
    
    # Revert category column to varchar
    op.execute("ALTER TABLE characteristics ALTER COLUMN category TYPE VARCHAR(50)")