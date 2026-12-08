"""Add academic document terms, activation, archival, and duplicate protection."""

from alembic import op
import sqlalchemy as sa


revision = "20261208_academic_docs"
down_revision = "20261207_academic"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "academic_documents",
        sa.Column("academic_term", sa.String(128), nullable=False, server_default="General"),
    )
    op.add_column(
        "academic_documents",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "academic_documents",
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_index("ix_academic_documents_sha256", table_name="academic_documents")
    op.create_index(
        "uq_academic_documents_sha256",
        "academic_documents",
        ["sha256"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_academic_documents_sha256", table_name="academic_documents")
    op.create_index(
        "ix_academic_documents_sha256",
        "academic_documents",
        ["sha256"],
    )
    op.drop_column("academic_documents", "archived_at")
    op.drop_column("academic_documents", "is_active")
    op.drop_column("academic_documents", "academic_term")
