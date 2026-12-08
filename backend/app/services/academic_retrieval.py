"""Term-scoped retrieval from active academic knowledge documents."""
from __future__ import annotations

import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from .academic_terms import MONTH_YEAR_PATTERN, normalize_academic_term
from .embeddings import embed_query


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

    embedding = embed_query(query)
    distance = m.AcademicKnowledgeChunk.embedding.cosine_distance(embedding)
    rows = db.execute(
        select(m.AcademicKnowledgeChunk, m.AcademicDocument, distance.label("distance"))
        .join(m.AcademicDocument, m.AcademicDocument.id == m.AcademicKnowledgeChunk.document_id)
        .where(m.AcademicKnowledgeChunk.document_id.in_([doc.id for doc in eligible]))
        .order_by(distance)
        .limit(5)
    ).all()
    return {
        "resolved_term": resolved_term,
        "grading_policy_available": grading_policy_available,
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
