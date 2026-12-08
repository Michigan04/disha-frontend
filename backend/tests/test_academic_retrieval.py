import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import models as m
from app.services import academic_retrieval
from app.services.academic_retrieval import (
    _document_is_applicable,
    _resolve_term,
    _term_key,
    retrieve_active_academic_knowledge,
    search_academic_knowledge,
)


def _document(category, term, *, active=True, status="ready", archived_at=None):
    return SimpleNamespace(
        category=category,
        academic_term=term,
        is_active=active,
        status=status,
        archived_at=archived_at,
    )


def test_handbook_is_global_but_grading_policies_are_term_scoped():
    sep = _term_key("Sep 2026")
    jan = _term_key("Jan 2026")

    assert _document_is_applicable(_document("handbook", "General"), sep)
    assert _document_is_applicable(_document("grading_policy", "September 2026"), sep)
    assert _document_is_applicable(_document("grading_policy", " sEP\t 2026 "), sep)
    assert not _document_is_applicable(_document("grading_policy", "Jan 2026"), sep)
    assert not _document_is_applicable(_document("grading_policy", "General"), sep)
    assert not _document_is_applicable(_document("grading_policy", "Sep 2026"), jan)
    assert not _document_is_applicable(
        _document("handbook", "General", active=False),
        sep,
    )


def test_term_resolution_uses_explicit_term_then_context_without_global_fallback():
    terms = [
        SimpleNamespace(name="Jan 2026", is_active=False),
        SimpleNamespace(name="Sep 2026", is_active=True),
    ]

    class FakeDB:
        def scalars(self, _statement):
            return SimpleNamespace(all=lambda: terms)

    db = FakeDB()
    assert _resolve_term(db, "What is the grading policy for September 2026?") == (
        "September 2026",
        "september 2026",
    )
    assert _resolve_term(db, "What about the grading policy?", "For Jan 2026") == (
        "January 2026",
        "january 2026",
    )
    assert _resolve_term(db, "What is the grading policy?") == (None, None)
    assert _resolve_term(db, "Compare Jan 2026 and Sep 2026 policies") == (None, None)


def test_only_students_can_query_academic_knowledge():
    with pytest.raises(HTTPException) as error:
        search_academic_knowledge(
            None,
            SimpleNamespace(role=m.UserRole.admin),
            "grading policy",
        )

    assert error.value.status_code == 403


def test_vector_search_receives_only_handbook_and_matching_term_documents(monkeypatch):
    handbook = SimpleNamespace(
        id=uuid.uuid4(),
        title="Student Handbook",
        category="handbook",
        academic_term="General",
        version=3,
        status="ready",
        is_active=True,
        archived_at=None,
    )
    september_policy = SimpleNamespace(
        id=uuid.uuid4(),
        title="September Grading Policy",
        category="grading_policy",
        academic_term="September 2026",
        version=1,
        status="ready",
        is_active=True,
        archived_at=None,
    )
    january_policy = SimpleNamespace(
        id=uuid.uuid4(),
        title="January Grading Policy",
        category="grading_policy",
        academic_term="Jan 2026",
        version=1,
        status="ready",
        is_active=True,
        archived_at=None,
    )
    terms = [
        SimpleNamespace(name="Jan 2026", is_active=False),
        SimpleNamespace(name="Sep 2026", is_active=True),
    ]
    chunk = SimpleNamespace(
        chunk_index=0,
        page_start=4,
        page_end=4,
        content="September-specific rule.",
    )
    seen = {}

    class FakeDB:
        def scalars(self, statement):
            return SimpleNamespace(all=lambda: terms if "academic_terms" in str(statement) else [
                handbook,
                september_policy,
                january_policy,
            ])

        def execute(self, statement):
            params = statement.compile().params
            seen["document_ids"] = next(
                value for value in params.values()
                if isinstance(value, (tuple, list)) and all(isinstance(item, type(handbook.id)) for item in value)
            )
            return SimpleNamespace(all=lambda: [(chunk, september_policy, 0.1)])

    monkeypatch.setattr(academic_retrieval, "embed_query", lambda _query: [0.0] * 768)
    result = retrieve_active_academic_knowledge(
        FakeDB(),
        "What does the grading policy say for September 2026?",
    )

    assert set(seen["document_ids"]) == {handbook.id, september_policy.id}
    assert {item["title"] for item in result["documents"]} == {"September Grading Policy"}
    assert result["resolved_term"] == "September 2026"
    assert result["grading_policy_available"] is True
    assert result["documents"][0]["version"] == 1
    assert result["documents"][0]["academic_term"] == "September 2026"
    assert result["documents"][0]["page_start"] == 4
    assert result["documents"][0]["page_end"] == 4


def test_missing_term_grading_policy_does_not_exclude_handbook_chunks(monkeypatch):
    handbook = SimpleNamespace(
        id=uuid.uuid4(),
        title="Student Handbook",
        category="handbook",
        academic_term="General",
        version=3,
        status="ready",
        is_active=True,
        archived_at=None,
    )
    terms = [SimpleNamespace(name="September 2026", is_active=True)]
    chunk = SimpleNamespace(
        chunk_index=0,
        page_start=2,
        page_end=2,
        content="Degree completion rule.",
    )
    seen = {}

    class FakeDB:
        def scalars(self, statement):
            return SimpleNamespace(all=lambda: terms if "academic_terms" in str(statement) else [handbook])

        def execute(self, statement):
            params = statement.compile().params
            seen["document_ids"] = next(
                value for value in params.values()
                if isinstance(value, (tuple, list)) and all(isinstance(item, type(handbook.id)) for item in value)
            )
            return SimpleNamespace(all=lambda: [(chunk, handbook, 0.1)])

    monkeypatch.setattr(academic_retrieval, "embed_query", lambda _query: [0.0] * 768)
    result = retrieve_active_academic_knowledge(
        FakeDB(),
        "What is the grading policy for January 2027?",
    )

    assert result["resolved_term"] == "January 2027"
    assert result["grading_policy_available"] is False
    assert set(seen["document_ids"]) == {handbook.id}
    assert [item["title"] for item in result["documents"]] == ["Student Handbook"]


def test_unresolved_student_term_never_falls_back_to_globally_active_policy(monkeypatch):
    handbook = SimpleNamespace(
        id=uuid.uuid4(),
        title="Student Handbook",
        category="handbook",
        academic_term="General",
        version=3,
        status="ready",
        is_active=True,
        archived_at=None,
    )
    active_policy = SimpleNamespace(
        id=uuid.uuid4(),
        title="September Grading Policy",
        category="grading_policy",
        academic_term="September 2026",
        version=1,
        status="ready",
        is_active=True,
        archived_at=None,
    )
    terms = [SimpleNamespace(name="September 2026", is_active=True)]
    chunk = SimpleNamespace(
        chunk_index=0,
        page_start=2,
        page_end=2,
        content="Handbook guidance.",
    )
    seen = {}

    class FakeDB:
        def scalars(self, statement):
            return SimpleNamespace(all=lambda: terms if "academic_terms" in str(statement) else [handbook, active_policy])

        def execute(self, statement):
            params = statement.compile().params
            seen["document_ids"] = next(
                value for value in params.values()
                if isinstance(value, (tuple, list)) and all(isinstance(item, type(handbook.id)) for item in value)
            )
            return SimpleNamespace(all=lambda: [(chunk, handbook, 0.1)])

    monkeypatch.setattr(academic_retrieval, "embed_query", lambda _query: [0.0] * 768)
    result = retrieve_active_academic_knowledge(
        FakeDB(),
        "What assessment rules apply to my current courses?",
    )

    assert result["resolved_term"] is None
    assert result["grading_policy_available"] is None
    assert set(seen["document_ids"]) == {handbook.id}
    assert [item["title"] for item in result["documents"]] == ["Student Handbook"]


def test_ambiguous_term_returns_none_grading_policy_availability():
    terms = [SimpleNamespace(name="September 2026", is_active=True)]

    class FakeDB:
        def scalars(self, statement):
            return SimpleNamespace(all=lambda: terms if "academic_terms" in str(statement) else [])

    result = retrieve_active_academic_knowledge(
        FakeDB(),
        "Compare September 2026 and January 2027 grading policies.",
    )

    assert result["resolved_term"] is None
    assert result["grading_policy_available"] is None
    assert result["documents"] == []


@pytest.mark.parametrize(
    ("status", "active", "archived_at"),
    [
        ("ready", False, None),
        ("ready", True, object()),
        ("processing", True, None),
    ],
)
def test_inactive_archived_or_non_ready_grading_policy_is_unavailable(
    status, active, archived_at
):
    terms = [SimpleNamespace(name="September 2026", is_active=True)]
    grading_policy = SimpleNamespace(
        id=uuid.uuid4(),
        title="September Grading Policy",
        category="grading_policy",
        academic_term="Sep 2026",
        status=status,
        is_active=active,
        archived_at=archived_at,
    )

    class FakeDB:
        def scalars(self, statement):
            return SimpleNamespace(all=lambda: terms if "academic_terms" in str(statement) else [grading_policy])

    result = retrieve_active_academic_knowledge(
        FakeDB(),
        "What is the grading policy for September 2026?",
    )

    assert result["grading_policy_available"] is False
    assert result["documents"] == []
