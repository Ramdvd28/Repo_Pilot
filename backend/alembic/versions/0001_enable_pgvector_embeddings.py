"""Enable pgvector and add embedding storage to code_chunks

Revision ID: 0001_enable_pgvector
Revises: 
Create Date: 2026-12-02 20:55:00.000000

"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from app.core.config import settings
from app.core.database import Base
import app.models  # noqa: F401

# revision identifiers, used by Alembic.
revision: str = "0001_enable_pgvector"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EMBEDDING_DIM = settings.EMBEDDING_DIMENSIONS or 768


def upgrade() -> None:
    if context.is_offline_mode():
        dialect_name = context.get_context().dialect.name
        if dialect_name == "postgresql":
            op.execute("CREATE EXTENSION IF NOT EXISTS vector")
            op.execute(f"ALTER TABLE code_chunks ADD COLUMN IF NOT EXISTS embedding vector({EMBEDDING_DIM})")
            op.execute("ALTER TABLE code_chunks ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(100)")
            op.execute(
                "CREATE INDEX IF NOT EXISTS idx_code_chunks_embedding "
                "ON code_chunks USING hnsw (embedding vector_cosine_ops)"
            )
        else:
            op.add_column("code_chunks", sa.Column("embedding", sa.JSON(), nullable=True))
            op.add_column("code_chunks", sa.Column("embedding_model", sa.String(length=100), nullable=True))
        return

    bind = op.get_bind()
    dialect_name = bind.dialect.name

    if dialect_name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # Bootstrap all schema tables if running on a clean database
    if "code_chunks" not in existing_tables:
        Base.metadata.create_all(bind=bind)
    else:
        existing_cols = {col["name"] for col in inspector.get_columns("code_chunks")}
        if "embedding" not in existing_cols:
            col_type = Vector(EMBEDDING_DIM) if dialect_name == "postgresql" else sa.JSON()
            op.add_column("code_chunks", sa.Column("embedding", col_type, nullable=True))
        if "embedding_model" not in existing_cols:
            op.add_column("code_chunks", sa.Column("embedding_model", sa.String(length=100), nullable=True))

    if dialect_name == "postgresql":
        try:
            op.execute(
                "CREATE INDEX IF NOT EXISTS idx_code_chunks_embedding "
                "ON code_chunks USING hnsw (embedding vector_cosine_ops)"
            )
        except Exception:
            op.execute(
                "CREATE INDEX IF NOT EXISTS idx_code_chunks_embedding "
                "ON code_chunks USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)"
            )


def downgrade() -> None:
    if context.is_offline_mode():
        dialect_name = context.get_context().dialect.name
        if dialect_name == "postgresql":
            op.execute("DROP INDEX IF EXISTS idx_code_chunks_embedding")
        op.drop_column("code_chunks", "embedding_model")
        op.drop_column("code_chunks", "embedding")
        return

    bind = op.get_bind()
    dialect_name = bind.dialect.name
    inspector = sa.inspect(bind)
    if "code_chunks" not in inspector.get_table_names():
        return

    if dialect_name == "postgresql":
        op.execute("DROP INDEX IF EXISTS idx_code_chunks_embedding")

    existing_cols = {col["name"] for col in inspector.get_columns("code_chunks")}
    if "embedding_model" in existing_cols:
        op.drop_column("code_chunks", "embedding_model")
    if "embedding" in existing_cols:
        op.drop_column("code_chunks", "embedding")
