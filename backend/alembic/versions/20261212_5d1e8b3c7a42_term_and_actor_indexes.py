"""Indexes for term lookups and the audit log's person filter

- assessment_scores (academic_term_id, kind, week): "latest assignment week this
  term" on the staff dashboard, and the duplicate check when importing a week.
- course_results / registrations (academic_term_id): "latest term with results or
  registrations" on the data-freshness panel. HASH, like the other equality-only
  foreign keys (see a7c4e2f91b30).
- audit_logs (actor_user_id): filtering the audit log by the person who acted.

Revision ID: 5d1e8b3c7a42
Revises: 20261211_same_pdf_versions
Create Date: 2026-12-08
"""
from alembic import op


revision = "5d1e8b3c7a42"
down_revision = "20261211_same_pdf_versions"
branch_labels = None
depends_on = None

BTREE = [("assessment_scores", "ix_assessment_scores_term_kind_week", ["academic_term_id", "kind", "week"])]
HASH = [
    ("course_results", "ix_course_results_term", "academic_term_id"),
    ("registrations", "ix_registrations_term", "academic_term_id"),
    ("audit_logs", "ix_audit_logs_actor", "actor_user_id"),
]


def upgrade() -> None:
    for table, name, cols in BTREE:
        op.create_index(name, table, cols, if_not_exists=True)
    for table, name, col in HASH:
        op.create_index(name, table, [col], postgresql_using="hash", if_not_exists=True)


def downgrade() -> None:
    for table, name, *_ in BTREE + HASH:
        op.drop_index(name, table_name=table, if_exists=True)
