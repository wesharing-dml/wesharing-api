"""add_space_images_table

Revision ID: 01496b40635b
Revises: 13548271db88
Create Date: 2025-12-16 16:21:00.982738

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '01496b40635b'
down_revision: Union[str, Sequence[str], None] = '13548271db88'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'space_images',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('space_id', sa.Integer(), nullable=False, comment='공간 ID'),
        sa.Column('type', sa.String(length=50), nullable=False, comment='자산 타입 (image, video, etc.)'),
        sa.Column('key', sa.String(), nullable=False, comment='S3 키 또는 파일 경로'),
        sa.Column('sort', sa.Integer(), nullable=False, server_default='0', comment='정렬 순서'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['space_id'], ['spaces.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_space_images_space_id', 'space_images', ['space_id'], unique=False)
    op.create_index('idx_space_images_space_id_sort', 'space_images', ['space_id', 'sort'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('idx_space_images_space_id_sort', table_name='space_images')
    op.drop_index('idx_space_images_space_id', table_name='space_images')
    op.drop_table('space_images')
