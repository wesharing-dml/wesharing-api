"""add space search GIN trigram indexes

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-02-19 13:00:00

단일 텍스트(q) OR 검색 성능을 위한 pg_trgm GIN 인덱스 추가.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
    op.create_index(
        "idx_spaces_space_type_trgm",
        "spaces",
        ["space_type"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"space_type": "gin_trgm_ops"},
    )
    op.create_index(
        "idx_spaces_space_type_desc_trgm",
        "spaces",
        ["space_type_description"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"space_type_description": "gin_trgm_ops"},
    )
    op.create_index(
        "idx_spaces_memory_narrative_trgm",
        "spaces",
        ["memory_narrative"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"memory_narrative": "gin_trgm_ops"},
    )
    op.create_index(
        "idx_spaces_zip_code_trgm",
        "spaces",
        ["zip_code"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"zip_code": "gin_trgm_ops"},
    )
    op.create_index(
        "idx_spaces_address_detail_trgm",
        "spaces",
        ["address_detail"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"address_detail": "gin_trgm_ops"},
    )


def downgrade() -> None:
    op.drop_index("idx_spaces_address_detail_trgm", table_name="spaces", postgresql_using="gin", postgresql_ops={"address_detail": "gin_trgm_ops"})
    op.drop_index("idx_spaces_zip_code_trgm", table_name="spaces", postgresql_using="gin", postgresql_ops={"zip_code": "gin_trgm_ops"})
    op.drop_index("idx_spaces_memory_narrative_trgm", table_name="spaces", postgresql_using="gin", postgresql_ops={"memory_narrative": "gin_trgm_ops"})
    op.drop_index("idx_spaces_space_type_desc_trgm", table_name="spaces", postgresql_using="gin", postgresql_ops={"space_type_description": "gin_trgm_ops"})
    op.drop_index("idx_spaces_space_type_trgm", table_name="spaces", postgresql_using="gin", postgresql_ops={"space_type": "gin_trgm_ops"})
