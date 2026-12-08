"""Enforce unique active handbook and term-specific grading documents."""

from alembic import op
import sqlalchemy as sa


revision = "20261209_academic_scopes"
down_revision = "20261208_academic_docs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            r"""
            WITH normalized AS (
                SELECT
                    id,
                    btrim(regexp_replace(academic_term, '\s+', ' ', 'g')) AS term
                FROM academic_documents
            )
            UPDATE academic_documents AS document
            SET academic_term = CASE
                WHEN lower(normalized.term) = 'general' THEN 'General'
                WHEN normalized.term ~* '^(jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|jun(e)?|jul(y)?|aug(ust)?|sep(t(ember)?)?|oct(ober)?|nov(ember)?|dec(ember)?)\s+[0-9]{4}$'
                    THEN CASE left(lower(split_part(normalized.term, ' ', 1)), 3)
                        WHEN 'jan' THEN 'January'
                        WHEN 'feb' THEN 'February'
                        WHEN 'mar' THEN 'March'
                        WHEN 'apr' THEN 'April'
                        WHEN 'may' THEN 'May'
                        WHEN 'jun' THEN 'June'
                        WHEN 'jul' THEN 'July'
                        WHEN 'aug' THEN 'August'
                        WHEN 'sep' THEN 'September'
                        WHEN 'oct' THEN 'October'
                        WHEN 'nov' THEN 'November'
                        WHEN 'dec' THEN 'December'
                    END || ' ' || split_part(normalized.term, ' ', 2)
                ELSE normalized.term
            END
            FROM normalized
            WHERE document.id = normalized.id
            """
        )
    )
    op.execute(
        sa.text(
            """
            WITH ranked AS (
                SELECT
                    id,
                    row_number() OVER (
                        PARTITION BY category,
                            CASE WHEN category = 'handbook' THEN 'General' ELSE academic_term END
                        ORDER BY version DESC, updated_at DESC, created_at DESC, id
                    ) AS version_rank
                FROM academic_documents
                WHERE category IN ('handbook', 'grading_policy')
                  AND is_active IS TRUE
                  AND archived_at IS NULL
            )
            UPDATE academic_documents AS document
            SET is_active = FALSE,
                archived_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            FROM ranked
            WHERE document.id = ranked.id
              AND ranked.version_rank > 1
            """
        )
    )
    op.create_index(
        "uq_academic_documents_active_handbook",
        "academic_documents",
        ["category"],
        unique=True,
        postgresql_where=sa.text(
            "category = 'handbook' AND is_active IS TRUE AND archived_at IS NULL"
        ),
    )
    op.create_index(
        "uq_academic_documents_active_grading_term",
        "academic_documents",
        ["academic_term"],
        unique=True,
        postgresql_where=sa.text(
            "category = 'grading_policy' AND is_active IS TRUE AND archived_at IS NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_academic_documents_active_grading_term",
        table_name="academic_documents",
    )
    op.drop_index(
        "uq_academic_documents_active_handbook",
        table_name="academic_documents",
    )
