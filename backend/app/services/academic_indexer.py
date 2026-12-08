"""Index academic PDFs into PostgreSQL with Nomic embeddings."""

import hashlib
import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from .academic_documents import extract_pdf_pages, chunk_academic_pages
from .academic_terms import normalize_academic_term
from .embeddings import embed_document, embed_documents_remote, remote_embeddings_enabled

logger = logging.getLogger(__name__)


def embed_chunks(texts: list[str]) -> tuple[list, list]:
    """Embed passages with every model available: Ollama (local) and the free OpenRouter
    model (works on Vercel). Either may be missing, but not both."""
    try:
        local = [embed_document(text) for text in texts]
    except RuntimeError as exc:
        logger.warning("Ollama embeddings unavailable (%s); indexing with OpenRouter only", exc)
        local = [None] * len(texts)
    remote = [None] * len(texts)
    if remote_embeddings_enabled():
        try:
            remote = embed_documents_remote(texts)
        except RuntimeError as exc:
            logger.warning("OpenRouter embeddings unavailable (%s)", exc)
    if texts and local[0] is None and remote[0] is None:
        raise RuntimeError("No embedding service is reachable (Ollama or OpenRouter).")
    return local, remote


def backfill_remote_embeddings(db: Session) -> int:
    """Add OpenRouter vectors to passages indexed before they existed. Returns the count."""
    rows = db.scalars(
        select(m.AcademicKnowledgeChunk).where(m.AcademicKnowledgeChunk.embedding_remote.is_(None))
        .order_by(m.AcademicKnowledgeChunk.document_id, m.AcademicKnowledgeChunk.chunk_index)
    ).all()
    for start in range(0, len(rows), 64):
        batch = rows[start:start + 64]
        for row, vector in zip(batch, embed_documents_remote([row.content for row in batch])):
            row.embedding_remote = vector
        db.commit()
        logger.info("Backfilled %s of %s passages", start + len(batch), len(rows))
    return len(rows)


class DuplicateAcademicDocumentError(ValueError):
    """The PDF hash belongs to another non-failed document."""


def index_academic_pdf(
    db: Session,
    pdf_bytes: bytes,
    *,
    title: str,
    filename: str,
    uploaded_by: uuid.UUID | None,
    category: str = "general",
    academic_term: str = "General",
    version: int = 1,
    logical_document_id: uuid.UUID | None = None,
    replace_document_id: uuid.UUID | None = None,
) -> m.AcademicDocument:
    """Extract, embed and store an academic PDF in one transaction."""

    title = title.strip()
    filename = filename.strip()
    academic_term = normalize_academic_term(academic_term)

    if not title:
        raise ValueError("Document title is required.")

    if not filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are supported.")

    if not pdf_bytes:
        raise ValueError("The uploaded PDF is empty.")

    sha256 = hashlib.sha256(pdf_bytes).hexdigest()

    try:
        bind = getattr(db, "bind", None)
        if bind is not None and bind.dialect.name == "postgresql":
            lock_key = int.from_bytes(bytes.fromhex(sha256[:16]), "big", signed=True)
            # Serialize hash checks now that versions may share content hashes.
            db.execute(select(func.pg_advisory_xact_lock(lock_key)))

        duplicate_query = select(m.AcademicDocument).where(
            m.AcademicDocument.sha256 == sha256,
            m.AcademicDocument.status != "failed",
        )
        if replace_document_id is not None:
            duplicate_query = duplicate_query.where(
                m.AcademicDocument.id != replace_document_id
            )
        duplicate = db.scalar(duplicate_query.with_for_update())
        if (
            duplicate
            and duplicate.status != "failed"
            and duplicate.id != replace_document_id
        ):
            raise DuplicateAcademicDocumentError(
                f"This PDF is already indexed as '{duplicate.title}'."
            )

        failed_query = select(m.AcademicDocument).where(
            m.AcademicDocument.sha256 == sha256,
            m.AcademicDocument.status == "failed",
        )
        if logical_document_id is not None:
            failed_query = failed_query.where(
                m.AcademicDocument.logical_document_id == logical_document_id
            )
        elif replace_document_id is not None:
            failed_query = failed_query.where(
                m.AcademicDocument.id == replace_document_id
            )
        existing = db.scalar(failed_query.with_for_update())
        if existing is None and replace_document_id is None and logical_document_id is None:
            existing = db.scalar(failed_query.with_for_update())

        pages = extract_pdf_pages(pdf_bytes)
        chunks = chunk_academic_pages(pages)

        if not chunks:
            raise ValueError("No indexable text was found in the PDF.")

        if existing:
            stored_chunks = db.scalar(
                select(func.count())
                .select_from(m.AcademicKnowledgeChunk)
                .where(m.AcademicKnowledgeChunk.document_id == existing.id)
            )
            if stored_chunks:
                raise ValueError(
                    "This failed document already has stored chunks and cannot be retried safely."
                )
            document = existing
            document.title = title
            document.filename = filename
            document.category = category.strip() or "general"
            document.academic_term = academic_term.strip() or "General"
            document.version = version
            document.logical_document_id = (
                logical_document_id
                or getattr(existing, "logical_document_id", None)
                or existing.id
            )
            document.status = "processing"
            document.is_active = False
            document.uploaded_by = uploaded_by
            document.page_count = max(page.page_number for page in pages)
            document.chunk_count = 0
            document.error_message = None
        else:
            document_id = uuid.uuid4()
            document = m.AcademicDocument(
                id=document_id,
                logical_document_id=logical_document_id or document_id,
                title=title,
                filename=filename,
                sha256=sha256,
                category=category.strip() or "general",
                academic_term=academic_term.strip() or "General",
                version=version,
                status="processing",
                is_active=False,
                uploaded_by=uploaded_by,
                page_count=max(page.page_number for page in pages),
                chunk_count=0,
            )
            db.add(document)
        db.flush()

        knowledge_chunks = []

        local_vectors, remote_vectors = embed_chunks([chunk.content for chunk in chunks])
        for chunk, embedding, embedding_remote in zip(chunks, local_vectors, remote_vectors):
            knowledge_chunks.append(
                m.AcademicKnowledgeChunk(
                    document_id=document.id,
                    chunk_index=chunk.chunk_index,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    content=chunk.content,
                    embedding=embedding,
                    embedding_remote=embedding_remote,
                )
            )

        db.add_all(knowledge_chunks)

        document.chunk_count = len(knowledge_chunks)
        document.status = "ready"
        document.error_message = None

        db.commit()
        db.refresh(document)

        return document

    except Exception:
        db.rollback()
        raise


if __name__ == "__main__":
    # python -m app.services.academic_indexer --backfill-remote
    import sys

    from ..database import SessionLocal

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if "--backfill-remote" not in sys.argv:
        sys.exit("Usage: python -m app.services.academic_indexer --backfill-remote")
    with SessionLocal() as session:
        print(f"Added OpenRouter vectors to {backfill_remote_embeddings(session)} passages.")
