"""Academic passages searchable without Ollama (for Vercel)

Ask Disha finds handbook passages by meaning. Locally the question is embedded with
Ollama (nomic, the `embedding` column). Vercel has no Ollama, so:

- `embedding_remote` holds a second vector from a free OpenRouter model, with an HNSW
  index, and questions on Vercel are embedded with that model;
- `embedding` becomes optional, so a document can be indexed without Ollama;
- a GIN full-text index serves keyword search, the last resort when neither embedding
  service answers.

Revision ID: 9b2f4c1e6d70
Revises: 5d1e8b3c7a42
Create Date: 2026-12-08
"""
from alembic import op


revision = "9b2f4c1e6d70"
down_revision = "5d1e8b3c7a42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $$ BEGIN
          IF to_regclass('academic_knowledge_chunks') IS NOT NULL THEN
            ALTER TABLE academic_knowledge_chunks ALTER COLUMN embedding DROP NOT NULL;
            ALTER TABLE academic_knowledge_chunks ADD COLUMN IF NOT EXISTS embedding_remote vector(1024);
            CREATE INDEX IF NOT EXISTS ix_academic_chunks_embedding_remote_hnsw
              ON academic_knowledge_chunks USING hnsw (embedding_remote vector_cosine_ops);
            CREATE INDEX IF NOT EXISTS ix_academic_chunks_content_fts ON academic_knowledge_chunks
              USING gin (to_tsvector('english'::regconfig, content));
          END IF;
        END $$
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_academic_chunks_content_fts")
    op.execute("DROP INDEX IF EXISTS ix_academic_chunks_embedding_remote_hnsw")
    op.execute("ALTER TABLE IF EXISTS academic_knowledge_chunks DROP COLUMN IF EXISTS embedding_remote")
