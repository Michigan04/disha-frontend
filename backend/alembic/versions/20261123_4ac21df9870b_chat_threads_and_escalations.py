"""Persist resumable chat threads and link human-review notifications.

Revision ID: 4ac21df9870b
Revises: 91d5c06f33a2
Create Date: 2026-11-23
"""
from alembic import op
import sqlalchemy as sa


revision = "4ac21df9870b"
down_revision = "91d5c06f33a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("student_id", sa.Uuid(), nullable=True),
        sa.Column("messages", sa.JSON(), nullable=False),
        sa.Column("escalated", sa.Boolean(), nullable=False),
        sa.Column("escalation_status", sa.String(length=16), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["student_id"], ["students.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_chat_conversations_user_updated",
        "chat_conversations",
        ["user_id", "updated_at"],
    )
    op.create_index(
        "ix_chat_conversations_student_updated",
        "chat_conversations",
        ["student_id", "updated_at"],
    )
    op.create_index(
        "ix_chat_conversations_expires_at",
        "chat_conversations",
        ["expires_at"],
    )
    op.add_column(
        "notifications",
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_notifications_conversation_id_chat_conversations",
        "notifications",
        "chat_conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_notifications_conversation_id_chat_conversations",
        "notifications",
        type_="foreignkey",
    )
    op.drop_column("notifications", "conversation_id")
    op.drop_index("ix_chat_conversations_student_updated", table_name="chat_conversations")
    op.drop_index("ix_chat_conversations_expires_at", table_name="chat_conversations")
    op.drop_index("ix_chat_conversations_user_updated", table_name="chat_conversations")
    op.drop_table("chat_conversations")
