"""Store privacy-minimal repeated support signals.

Revision ID: 91d5c06f33a2
Revises: a7c4e2f91b30
Create Date: 2026-11-19
"""
from alembic import op
import sqlalchemy as sa


revision = "91d5c06f33a2"
down_revision = "a7c4e2f91b30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_support_signals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("student_id", sa.Uuid(), nullable=False),
        sa.Column("signal_type", sa.String(length=24), nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["student_id"], ["students.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_chat_support_signals_student_time",
        "chat_support_signals",
        ["student_id", "detected_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_chat_support_signals_student_time", table_name="chat_support_signals")
    op.drop_table("chat_support_signals")
