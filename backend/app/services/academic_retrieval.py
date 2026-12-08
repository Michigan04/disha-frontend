"""Term-scoped retrieval from active academic knowledge documents."""
from __future__ import annotations

import re

from fastapi import HTTPException
from sqlalchemy import Integer, func, literal_column, select
from sqlalchemy.orm import Session

from .. import models as m
from .academic_terms import MONTH_YEAR_PATTERN, normalize_academic_term
from .embeddings import embed_query, embed_query_remote


# Passages further than this (cosine distance) from the question are not about it. On
# the indexed handbook, on-topic questions score about 0.15-0.30 and off-topic ones
# ("who won the cricket world cup?") 0.45 or more, so nothing unrelated reaches the model.
MAX_DISTANCE = 0.40
# Same idea for the OpenRouter model, whose distances run on a different scale: on the
# indexed handbook on-topic questions score 0.45-0.65, off-topic ones 0.85 or more.
MAX_DISTANCE_REMOTE = 0.70
TOP_K = 5
# Postgres full-text search on the same text, used when the embedding model (Ollama) is
# not reachable, as on Vercel. Same index-backed ranking, no external service.
FTS_CONFIG = "english"


# Words so common in these documents that matching them says nothing about relevance.
_COMMON = {"course", "courses", "student", "students", "learner", "learners", "term", "terms",
           "programme", "program", "iitm", "degree", "can", "will", "get", "happen", "happens"}


def _keyword_rows(db: Session, query: str, document_ids: list) -> list:
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2]
    words = list(dict.fromkeys(w for w in words if w not in _COMMON)) or list(dict.fromkeys(words))
    if not words:
        return []
    config = literal_column(f"'{FTS_CONFIG}'")
    # The config is written inline (not a bound parameter) so Postgres uses ix_academic_chunks_content_fts.
    vector = func.to_tsvector(config, m.AcademicKnowledgeChunk.content)
    any_word = func.to_tsquery(config, " | ".join(words))
    # Rank first by how many different question words a passage contains, then by
    # density (rank normalised by length), so one long table that repeats a single
    # word does not beat the paragraph that actually answers the question.
    coverage = sum(
        (vector.op("@@")(func.plainto_tsquery(config, word))).cast(Integer) for word in words
    )
    density = func.ts_rank(vector, any_word, 1)
    rows = db.execute(
        select(m.AcademicKnowledgeChunk, m.AcademicDocument, coverage.label("coverage"), density.label("density"))
        .join(m.AcademicDocument, m.AcademicDocument.id == m.AcademicKnowledgeChunk.document_id)
        .where(m.AcademicKnowledgeChunk.document_id.in_(document_ids), vector.op("@@")(any_word))
        .order_by(coverage.desc(), density.desc())
        .limit(TOP_K)
    ).all()
    # Reported as a distance-like score (0 = every word matched) so both paths look alike.
    return [(chunk, document, round(1 - int(cov) / len(words), 3)) for chunk, document, cov, _ in rows]


def _term_key(value: str) -> str:
    return normalize_academic_term(value).casefold()


def _mentioned_terms(text: str, terms: list[m.AcademicTerm]) -> list[str]:
    keys = {_term_key(match.group(0)) for match in MONTH_YEAR_PATTERN.finditer(text)}
    for term in terms:
        if re.search(rf"(?<!\w){re.escape(term.name)}(?!\w)", text, re.IGNORECASE):
            keys.add(_term_key(term.name))
    return sorted(keys)


def _resolve_term(
    db: Session,
    query: str,
    term_context: str = "",
) -> tuple[str | None, str | None]:
    terms = db.scalars(select(m.AcademicTerm).order_by(m.AcademicTerm.start_date.desc())).all()
    names = {
        _term_key(term.name): normalize_academic_term(term.name)
        for term in terms
    }

    mentioned = _mentioned_terms(query, terms)
    if not mentioned and term_context:
        mentioned = _mentioned_terms(term_context, terms)
    if len(mentioned) == 1:
        key = mentioned[0]
        return names.get(key, normalize_academic_term(key)), key
    if len(mentioned) > 1:
        return None, None

    return None, None


def _document_is_applicable(document: m.AcademicDocument, term_key: str | None) -> bool:
    if (
        document.status != "ready"
        or not document.is_active
        or document.archived_at is not None
    ):
        return False

    document_term = _term_key(document.academic_term)
    if document.category == "handbook":
        return document_term == "general"
    if document.category == "grading_policy":
        return term_key is not None and document_term == term_key
    return document_term == "general" or (
        term_key is not None and document_term == term_key
    )


def retrieve_active_academic_knowledge(
    db: Session,
    query: str,
    term_context: str = "",
) -> dict:
    """Return relevant chunks from active, applicable documents only."""
    resolved_term, term_key = _resolve_term(db, query, term_context)
    available = db.scalars(
        select(m.AcademicDocument).where(
            m.AcademicDocument.status == "ready",
            m.AcademicDocument.is_active.is_(True),
            m.AcademicDocument.archived_at.is_(None),
        )
    ).all()
    grading_policy_available = (
        None
        if term_key is None
        else any(
            document.category == "grading_policy"
            and document.status == "ready"
            and document.is_active
            and document.archived_at is None
            and _term_key(document.academic_term) == term_key
            for document in available
        )
    )
    eligible = [
        document for document in available
        if _document_is_applicable(document, term_key)
    ]
    if not eligible:
        return {
            "resolved_term": resolved_term,
            "grading_policy_available": grading_policy_available,
            "documents": [],
        }

    document_ids = [doc.id for doc in eligible]
    # 1. Ollama (local development), 2. the free OpenRouter model (Vercel), 3. keywords.
    rows, search = None, "keyword"
    for column, embed, max_distance, name in (
        (m.AcademicKnowledgeChunk.embedding, embed_query, MAX_DISTANCE, "semantic"),
        (m.AcademicKnowledgeChunk.embedding_remote, embed_query_remote, MAX_DISTANCE_REMOTE, "semantic-remote"),
    ):
        try:
            vector = embed(query)
        except (RuntimeError, OSError):
            continue  # this embedding service is not reachable here
        distance = column.cosine_distance(vector)
        found = db.execute(
            select(m.AcademicKnowledgeChunk, m.AcademicDocument, distance.label("distance"))
            .join(m.AcademicDocument, m.AcademicDocument.id == m.AcademicKnowledgeChunk.document_id)
            .where(m.AcademicKnowledgeChunk.document_id.in_(document_ids), column.is_not(None))
            .order_by(distance)
            .limit(TOP_K)
        ).all()
        if found:  # passages exist for this model (older ones may only have the other vector)
            rows = [row for row in found if row[2] is not None and float(row[2]) <= max_distance]
            search = name
            break
    if rows is None:
        rows = _keyword_rows(db, query, document_ids)
    return {
        "resolved_term": resolved_term,
        "grading_policy_available": grading_policy_available,
        "search": search,
        "documents": [
            {
                "title": document.title,
                "document_type": document.category,
                "academic_term": normalize_academic_term(document.academic_term),
                "version": document.version,
                "chunk_index": chunk.chunk_index,
                "page_start": chunk.page_start,
                "distance":float(_distance),
                "page_end": chunk.page_end,
                "content": chunk.content,
            }
            for chunk, document, _distance in rows
        ],
    }


def search_academic_knowledge(
    db: Session,
    user: m.User,
    query: str,
    term_context: str = "",
) -> dict:
    """Expose active academic knowledge to the signed-in student only."""
    if user.role != m.UserRole.student:
        raise HTTPException(403, "Only students can query academic knowledge.")
    if not query.strip():
        raise HTTPException(422, "Enter a question to search academic knowledge.")
    return retrieve_active_academic_knowledge(db, query, term_context)
