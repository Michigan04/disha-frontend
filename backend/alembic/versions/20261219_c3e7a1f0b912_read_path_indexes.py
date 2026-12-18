"""Indexes for the dashboard read paths (replacing the response cache)

The ETag / in-process response cache was removed: on Vercel every request paid an
extra data_version lookup and every write an extra UPSERT on one hot row, while the
per-instance store rarely hit. These btree indexes serve the reads behind
GET /api/staff/bootstrap, /api/me/student and /api/students directly:

- interventions (student_id, created_at): a student's interventions in order
  (staffdata.load_interventions, filtered to a caseload or one student).
- interventions (status, created_at): open / in-progress support plans
  (records.load_meta).
- student_assignments (student_id, assigned_at): assignment history in order.
- assessment_scores (student_id, academic_term_id): this term's scores for a set
  of students (records.load_students).
- oppe_exams (academic_term_id, exam_date): this term's OPPEs in date order.
- students (created_at, student_identifier): the ordered student list.
- data_imports (status, created_at): the latest committed / failed imports.

Revision ID: c3e7a1f0b912
Revises: 9b2f4c1e6d70
Create Date: 2026-12-19
"""
from alembic import op


revision = "c3e7a1f0b912"
down_revision = "9b2f4c1e6d70"
branch_labels = None
depends_on = None

INDEXES = [
    ("interventions", "ix_interventions_student_created", ["student_id", "created_at"]),
    ("interventions", "ix_interventions_status_created", ["status", "created_at"]),
    ("student_assignments", "ix_student_assignments_student_assigned", ["student_id", "assigned_at"]),
    ("assessment_scores", "ix_assessment_scores_student_term", ["student_id", "academic_term_id"]),
    ("oppe_exams", "ix_oppe_exams_term_date", ["academic_term_id", "exam_date"]),
    ("students", "ix_students_created_identifier", ["created_at", "student_identifier"]),
    ("data_imports", "ix_data_imports_status_created", ["status", "created_at"]),
]


def upgrade() -> None:
    for table, name, cols in INDEXES:
        op.create_index(name, table, cols, if_not_exists=True)


def downgrade() -> None:
    for table, name, _ in INDEXES:
        op.drop_index(name, table_name=table, if_exists=True)
