"""Allow identical PDF content across versions of the same logical document."""

from alembic import op


revision = "20261211_same_pdf_versions"
down_revision = "20261210_academic_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "uq_academic_documents_sha256",
        table_name="academic_documents",
    )
    op.execute("DROP INDEX IF EXISTS ix_academic_documents_sha256")
    op.create_index(
        "ix_academic_documents_sha256",
        "academic_documents",
        ["sha256"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_academic_documents_sha256",
        table_name="academic_documents",
    )
    op.create_index(
        "uq_academic_documents_sha256",
        "academic_documents",
        ["sha256"],
        unique=True,
    )
