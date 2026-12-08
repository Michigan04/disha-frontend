"""Associate academic document versions with a stable logical document."""

from alembic import op
import sqlalchemy as sa


revision = "20261210_academic_versions"
down_revision = "20261209_academic_scopes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "academic_documents",
        sa.Column("logical_document_id", sa.Uuid(), nullable=True),
    )
    op.execute(
        sa.text(
            """
            UPDATE academic_documents AS document
            SET logical_document_id = (
                SELECT candidate.id
                FROM academic_documents AS candidate
                WHERE lower(candidate.title) = lower(document.title)
                  AND candidate.category = document.category
                  AND candidate.academic_term = document.academic_term
                ORDER BY candidate.version, candidate.created_at, candidate.id
                LIMIT 1
            )
            WHERE document.logical_document_id IS NULL
            """
        )
    )
    op.alter_column(
        "academic_documents",
        "logical_document_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
    op.create_foreign_key(
        "fk_academic_documents_logical_document_id",
        "academic_documents",
        "academic_documents",
        ["logical_document_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_academic_documents_logical_document_id",
        "academic_documents",
        ["logical_document_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_academic_documents_logical_document_id",
        table_name="academic_documents",
    )
    op.drop_constraint(
        "fk_academic_documents_logical_document_id",
        "academic_documents",
        type_="foreignkey",
    )
    op.drop_column("academic_documents", "logical_document_id")
