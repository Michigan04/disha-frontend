"""Add academic knowledge documents and pgvector chunks.

Revision ID: 20261207_academic
Revises: 4ac21df9870b
"""

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector


revision = "20261207_academic"
down_revision = "4ac21df9870b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "academic_documents",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("category", sa.String(64), nullable=False, server_default="general"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"], ondelete="SET NULL"
        ),
    )

    op.create_index(
        "ix_academic_documents_status",
        "academic_documents",
        ["status"],
    )
    op.create_index(
        "ix_academic_documents_sha256",
        "academic_documents",
        ["sha256"],
    )

    op.create_table(
        "academic_knowledge_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=False),
        sa.Column("page_end", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(768), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["academic_documents.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "document_id",
            "chunk_index",
            name="uq_academic_chunk_document_index",
        ),
    )

    op.create_index(
        "ix_academic_chunks_document_id",
        "academic_knowledge_chunks",
        ["document_id"],
    )
    op.create_index(
        "ix_academic_chunks_embedding_hnsw",
        "academic_knowledge_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    op.drop_index(
        "ix_academic_chunks_embedding_hnsw",
        table_name="academic_knowledge_chunks",
    )
    op.drop_index(
        "ix_academic_chunks_document_id",
        table_name="academic_knowledge_chunks",
    )
    op.drop_table("academic_knowledge_chunks")

    op.drop_index(
        "ix_academic_documents_sha256",
        table_name="academic_documents",
    )
    op.drop_index(
        "ix_academic_documents_status",
        table_name="academic_documents",
    )
    op.drop_table("academic_documents")
