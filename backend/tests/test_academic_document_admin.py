import hashlib
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from app import models as m
from app.database import get_db
from app.deps import current_user
from app.main import app
from app.routers import admin as admin_router
from app.services.academic_documents import AcademicChunk, ExtractedPage
from app.services.academic_indexer import index_academic_pdf


def _admin_overrides(user, db):
    app.dependency_overrides[current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db


def test_handbook_and_grading_document_uploads_require_different_scopes():
    assert admin_router._academic_fields("Handbook", "handbook", "  gEnErAl  ") == (
        "Handbook",
        "handbook",
        "General",
    )
    with pytest.raises(HTTPException, match="Student Handbooks must use General scope"):
        admin_router._academic_fields("Handbook", "handbook", "September 2026")
    with pytest.raises(HTTPException, match="specific academic term"):
        admin_router._academic_fields("Grading policy", "grading_policy", "General")


@pytest.mark.parametrize(
    "term",
    ["Sep 2026", "september 2026", "  SEPT\t  2026  "],
)
def test_upload_term_variants_are_canonicalized(term):
    assert admin_router._academic_fields(
        "Grading Policy", "grading_policy", term
    ) == ("Grading Policy", "grading_policy", "September 2026")


def test_version_calculation_queries_the_canonical_term():
    class FakeDB:
        def scalar(self, statement):
            assert "September 2026" in statement.compile().params.values()
            return None

    assert admin_router._academic_version(
        FakeDB(), "Grading Policy", "grading_policy", " sEP   2026 "
    ) == 1


def test_non_admin_cannot_list_academic_documents(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    _admin_overrides(SimpleNamespace(role=m.UserRole.ta), object())

    try:
        with TestClient(app) as client:
            response = client.get("/api/admin/academic-documents")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403


def test_non_admin_cannot_preview_an_academic_document_version(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.ta)
    _admin_overrides(user, object())

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/preview",
                data={
                    "title": "Academic Guidelines",
                    "document_type": "academic_guidelines",
                    "academic_term": "September 2026",
                    "replace_document_id": str(uuid.uuid4()),
                },
                files={"file": ("guidelines.pdf", b"%PDF-1.7", "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403


def test_admin_preview_returns_extracted_text_without_storing_pdf(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)

    class FakeDB:
        def scalar(self, _statement):
            return None

    monkeypatch.setattr(
        admin_router.academic_documents,
        "extract_pdf_pages",
        lambda _raw: [ExtractedPage(page_number=1, text="Academic policy text.")],
    )
    _admin_overrides(user, FakeDB())
    pdf = b"%PDF-1.7 temporary preview"

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/preview",
                data={
                    "title": "Academic Policy",
                    "document_type": "academic_guidelines",
                    "academic_term": "September 2026",
                },
                files={"file": ("policy.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["pageCount"] == 1
    assert "Academic policy text." in response.json()["previewText"]


def test_failed_pdf_preview_is_retryable(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    failed = SimpleNamespace(id=uuid.uuid4(), title="Old title", version=1, status="failed")

    class FakeDB:
        def scalar(self, _statement):
            return failed

    monkeypatch.setattr(
        admin_router.academic_documents,
        "extract_pdf_pages",
        lambda _raw: [ExtractedPage(page_number=1, text="Retryable text.")],
    )
    _admin_overrides(user, FakeDB())
    pdf = b"%PDF-1.7 failed before"

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/preview",
                data={
                    "title": "Academic Policy",
                    "document_type": "academic_guidelines",
                    "academic_term": "  sEP\t  2026 ",
                },
                files={"file": ("handbook.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["retryingFailedDocument"] == str(failed.id)


def test_indexing_failure_is_recorded_without_retaining_pdf_bytes(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)

    class FakeDB:
        def __init__(self):
            self.added = []

        def scalar(self, _statement):
            return None

        def add(self, row):
            self.added.append(row)

        def commit(self):
            pass

        def rollback(self):
            pass

    db = FakeDB()
    monkeypatch.setattr(
        admin_router.academic_indexer,
        "index_academic_pdf",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Embedding service unavailable.")),
    )
    monkeypatch.setattr(admin_router, "audit", lambda *_args, **_kwargs: None)
    _admin_overrides(user, db)
    pdf = b"%PDF-1.7 temporary upload"

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/index",
                data={
                    "title": "Academic Policy",
                    "document_type": "academic_guidelines",
                    "academic_term": "  sEP\t  2026 ",
                    "expected_sha256": hashlib.sha256(pdf).hexdigest(),
                },
                files={"file": ("policy.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 500
    assert "failure is recorded" in response.json()["detail"]
    failed = next(row for row in db.added if isinstance(row, m.AcademicDocument))
    assert failed.status == "failed"
    assert failed.error_message == "Embedding service unavailable."
    assert failed.sha256 == hashlib.sha256(pdf).hexdigest()
    assert failed.academic_term == "September 2026"
    assert not hasattr(failed, "pdf_bytes")


def test_admin_index_requires_the_exact_pdf_that_was_previewed(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)

    class FakeDB:
        def scalar(self, _statement):
            return None

    called = []
    monkeypatch.setattr(
        admin_router.academic_indexer,
        "index_academic_pdf",
        lambda *_args, **_kwargs: called.append(True),
    )
    _admin_overrides(user, FakeDB())
    pdf = b"%PDF-1.7 changed after preview"

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/index",
                data={
                    "title": "Academic Policy",
                    "document_type": "academic_guidelines",
                    "academic_term": "September 2026",
                    "expected_sha256": hashlib.sha256(b"%PDF-1.7 old preview").hexdigest(),
                },
                files={"file": ("policy.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "changed after preview" in response.json()["detail"]
    assert called == []


def test_duplicate_ready_pdf_is_rejected(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    ready = SimpleNamespace(
        id=uuid.uuid4(),
        title="Approved Handbook",
        version=2,
        status="ready",
    )

    class FakeDB:
        def scalar(self, _statement):
            return ready

    called = []
    monkeypatch.setattr(
        admin_router.academic_indexer,
        "index_academic_pdf",
        lambda *_args, **_kwargs: called.append(True),
    )
    _admin_overrides(user, FakeDB())
    pdf = b"%PDF-1.7 duplicate ready"

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/index",
                data={
                    "title": "Another Handbook",
                    "document_type": "handbook",
                    "academic_term": "General",
                    "expected_sha256": hashlib.sha256(pdf).hexdigest(),
                },
                files={"file": ("handbook.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "Approved Handbook" in response.json()["detail"]
    assert called == []


def test_retrying_failed_pdf_updates_the_existing_document_record(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    pdf = b"%PDF-1.7 retry an existing record"
    existing = SimpleNamespace(
        id=uuid.uuid4(),
        title="Student Handbook",
        filename="old-name.pdf",
        sha256=hashlib.sha256(pdf).hexdigest(),
        version=3,
        category="handbook",
        academic_term="General",
        status="failed",
        is_active=False,
        archived_at=None,
        created_at=None,
        uploaded_by=None,
        page_count=0,
        chunk_count=0,
        error_message="Embedding service unavailable.",
    )

    class FakeDB:
        def __init__(self):
            self.added = []

        def scalar(self, statement):
            if "academic_knowledge_chunks" in str(statement):
                return 0
            return existing

        def add(self, row):
            self.added.append(row)

        def add_all(self, rows):
            self.added.extend(rows)

        def flush(self):
            pass

        def commit(self):
            pass

        def refresh(self, _row):
            pass

        def rollback(self):
            pass

    monkeypatch.setattr(
        "app.services.academic_indexer.extract_pdf_pages",
        lambda _pdf: [ExtractedPage(page_number=1, text="Approved rule.")],
    )
    monkeypatch.setattr(
        "app.services.academic_indexer.chunk_academic_pages",
        lambda _pages: [AcademicChunk(0, 1, 1, "Approved rule.")],
    )
    monkeypatch.setattr("app.services.academic_indexer.embed_document", lambda _text: [0.0] * 768)
    monkeypatch.setattr(admin_router, "audit", lambda *_args, **_kwargs: None)
    db = FakeDB()
    _admin_overrides(user, db)

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/index",
                data={
                    "title": "Student Handbook",
                    "document_type": "handbook",
                    "academic_term": "General",
                    "expected_sha256": hashlib.sha256(pdf).hexdigest(),
                },
                files={"file": ("handbook.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    assert response.json()["id"] == str(existing.id)
    assert response.json()["status"] == "ready"
    assert existing.version == 3
    assert existing.error_message is None
    assert len([row for row in db.added if isinstance(row, m.AcademicDocument)]) == 0


def test_failed_retry_updates_the_existing_failure_instead_of_inserting_another(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    pdf = b"%PDF-1.7 retry still failing"
    failed = SimpleNamespace(
        id=uuid.uuid4(),
        title="Student Handbook",
        filename="old-name.pdf",
        sha256=hashlib.sha256(pdf).hexdigest(),
        version=3,
        category="handbook",
        academic_term="General",
        status="failed",
        is_active=False,
        error_message="Previous indexing failure.",
    )

    class FakeDB:
        def __init__(self):
            self.added = []

        def scalar(self, _statement):
            return failed

        def add(self, row):
            self.added.append(row)

        def commit(self):
            pass

        def rollback(self):
            pass

    monkeypatch.setattr(
        admin_router.academic_indexer,
        "index_academic_pdf",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Still unavailable.")),
    )
    monkeypatch.setattr(admin_router, "audit", lambda *_args, **_kwargs: None)
    db = FakeDB()
    _admin_overrides(user, db)

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/index",
                data={
                    "title": "Student Handbook",
                    "document_type": "handbook",
                    "academic_term": "General",
                    "expected_sha256": hashlib.sha256(pdf).hexdigest(),
                },
                files={"file": ("handbook.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 500
    assert db.added == [failed]
    assert failed.error_message == "Still unavailable."
    assert failed.status == "failed"


def test_admin_can_preview_a_version_replacement_for_an_archived_document(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    archived = SimpleNamespace(
        id=uuid.uuid4(),
        title="Academic Guidelines",
        category="academic_guidelines",
        academic_term="September 2026",
        archived_at=object(),
    )

    class FakeDB:
        def get(self, _model, document_id):
            assert document_id == archived.id
            return archived

        def scalar(self, _statement):
            return None

    monkeypatch.setattr(
        admin_router.academic_documents,
        "extract_pdf_pages",
        lambda _raw: [ExtractedPage(page_number=1, text="Updated guidelines.")],
    )
    _admin_overrides(user, FakeDB())
    pdf = b"%PDF-1.7 replacement preview"

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/preview",
                data={
                    "title": archived.title,
                    "document_type": archived.category,
                    "academic_term": archived.academic_term,
                    "replace_document_id": str(archived.id),
                },
                files={"file": ("guidelines.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert "Updated guidelines." in response.json()["previewText"]


def test_preview_allows_the_selected_document_but_still_blocks_other_duplicates(
    monkeypatch,
):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    selected = SimpleNamespace(
        id=uuid.uuid4(),
        title="Academic Guidelines",
        category="academic_guidelines",
        academic_term="September 2026",
        status="ready",
        version=1,
        archived_at=None,
    )
    existing = SimpleNamespace(
        id=selected.id,
        title=selected.title,
        status="ready",
        version=selected.version,
    )

    class FakeDB:
        def __init__(self, duplicate):
            self.duplicate = duplicate

        def get(self, _model, _document_id):
            return selected

        def scalar(self, _statement):
            return self.duplicate

    monkeypatch.setattr(
        admin_router.academic_documents,
        "extract_pdf_pages",
        lambda _raw: [ExtractedPage(page_number=1, text="Version text.")],
    )
    pdf = b"%PDF-1.7 replacement already selected"
    _admin_overrides(user, FakeDB(existing))

    try:
        with TestClient(app) as client:
            replacement = client.post(
                "/api/admin/academic-documents/preview",
                data={
                    "title": selected.title,
                    "document_type": selected.category,
                    "academic_term": selected.academic_term,
                    "replace_document_id": str(selected.id),
                },
                files={"file": ("guidelines.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert replacement.status_code == 200
    assert replacement.json()["replacementDocumentId"] == str(selected.id)
    assert replacement.json()["retryingFailedDocument"] is None

    existing.id = uuid.uuid4()
    _admin_overrides(user, FakeDB(existing))
    try:
        with TestClient(app) as client:
            duplicate = client.post(
                "/api/admin/academic-documents/preview",
                data={
                    "title": selected.title,
                    "document_type": selected.category,
                    "academic_term": selected.academic_term,
                    "replace_document_id": str(selected.id),
                },
                files={"file": ("guidelines.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert duplicate.status_code == 409
    assert "already listed" in duplicate.json()["detail"]


@pytest.mark.parametrize("previous_state", ["active", "inactive", "archived"])
def test_new_version_is_indexed_then_activated_and_archives_previous(
    monkeypatch, previous_state
):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    previous = SimpleNamespace(
        id=uuid.uuid4(),
        logical_document_id=uuid.uuid4(),
        title="Academic Guidelines",
        category="academic_guidelines",
        academic_term="September 2026",
        sha256=hashlib.sha256(b"%PDF-1.7 replacement version").hexdigest(),
        version=1,
        status="ready",
        is_active=previous_state == "active",
        archived_at=object() if previous_state == "archived" else None,
    )
    previous.logical_document_id = previous.id
    indexed = SimpleNamespace(
        id=uuid.uuid4(),
        logical_document_id=previous.id,
        title=previous.title,
        category=previous.category,
        academic_term=previous.academic_term,
        version=2,
        status="ready",
        is_active=False,
        archived_at=None,
        created_at=None,
        page_count=2,
        chunk_count=3,
        error_message=None,
    )

    class FakeDB:
        def scalar(self, statement):
            if "sha256" in str(statement):
                return previous
            return 1

        def get(self, _model, document_id):
            assert document_id == previous.id
            return previous

        def scalars(self, _statement):
            return SimpleNamespace(all=lambda: [previous])

        def flush(self):
            pass

        def add(self, _row):
            pass

        def commit(self):
            pass

        def refresh(self, _row):
            pass

        def rollback(self):
            pass

    calls = []

    def index_version(_db, _raw, **kwargs):
        calls.append(kwargs)
        return indexed

    monkeypatch.setattr(admin_router.academic_indexer, "index_academic_pdf", index_version)
    monkeypatch.setattr(admin_router, "audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        admin_router.academic_documents,
        "extract_pdf_pages",
        lambda _raw: [ExtractedPage(page_number=1, text="Updated guidelines.")],
    )
    _admin_overrides(user, FakeDB())
    pdf = b"%PDF-1.7 replacement version"

    try:
        with TestClient(app) as client:
            preview = client.post(
                "/api/admin/academic-documents/preview",
                data={
                    "title": previous.title,
                    "document_type": previous.category,
                    "academic_term": previous.academic_term,
                    "replace_document_id": str(previous.id),
                },
                files={"file": ("guidelines-v2.pdf", pdf, "application/pdf")},
            )
            response = client.post(
                "/api/admin/academic-documents/index",
                data={
                    "title": previous.title,
                    "document_type": previous.category,
                    "academic_term": previous.academic_term,
                    "expected_sha256": preview.json()["sha256"],
                    "replace_document_id": preview.json()["replacementDocumentId"],
                },
                files={"file": ("guidelines-v2.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    assert preview.status_code == 200
    assert preview.json()["replacementDocumentId"] == str(previous.id)
    assert response.status_code == 201
    assert response.json()["version"] == 2
    assert response.json()["active"] is True
    assert response.json()["archived"] is False
    assert calls[0]["version"] == 2
    assert calls[0]["logical_document_id"] == previous.id
    assert previous.is_active is False
    assert previous.archived_at is not None


def test_failed_new_version_preserves_the_active_previous_version(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    previous = SimpleNamespace(
        id=uuid.uuid4(),
        logical_document_id=None,
        title="Academic Guidelines",
        category="academic_guidelines",
        academic_term="September 2026",
        version=1,
        status="ready",
        is_active=True,
        archived_at=None,
    )
    previous.logical_document_id = previous.id

    class FakeDB:
        def __init__(self):
            self.added = []

        def scalar(self, statement):
            if "sha256" in str(statement):
                return None
            return 1

        def get(self, _model, _document_id):
            return previous

        def add(self, row):
            self.added.append(row)

        def commit(self):
            pass

        def rollback(self):
            pass

    monkeypatch.setattr(
        admin_router.academic_indexer,
        "index_academic_pdf",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("Embedding service unavailable.")
        ),
    )
    monkeypatch.setattr(admin_router, "audit", lambda *_args, **_kwargs: None)
    db = FakeDB()
    _admin_overrides(user, db)
    pdf = b"%PDF-1.7 failed replacement"

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/admin/academic-documents/index",
                data={
                    "title": previous.title,
                    "document_type": previous.category,
                    "academic_term": previous.academic_term,
                    "expected_sha256": hashlib.sha256(pdf).hexdigest(),
                    "replace_document_id": str(previous.id),
                },
                files={"file": ("guidelines-v2.pdf", pdf, "application/pdf")},
            )
    finally:
        app.dependency_overrides.clear()

    failed = next(row for row in db.added if isinstance(row, m.AcademicDocument))
    assert response.status_code == 500
    assert failed.status == "failed"
    assert failed.version == 2
    assert failed.logical_document_id == previous.id
    assert previous.is_active is True
    assert previous.archived_at is None


def test_active_document_unique_indexes_are_term_scoped():
    indexes = {index.name: index for index in m.AcademicDocument.__table__.indexes}
    grading_ddl = str(
        CreateIndex(indexes["uq_academic_documents_active_grading_term"]).compile(
            dialect=postgresql.dialect()
        )
    )
    handbook_ddl = str(
        CreateIndex(indexes["uq_academic_documents_active_handbook"]).compile(
            dialect=postgresql.dialect()
        )
    )

    assert "CREATE UNIQUE INDEX" in grading_ddl
    assert "ON academic_documents (academic_term)" in grading_ddl
    assert "category = 'grading_policy'" in grading_ddl
    assert "is_active IS TRUE AND archived_at IS NULL" in grading_ddl
    assert "CREATE UNIQUE INDEX" in handbook_ddl
    assert "ON academic_documents (category)" in handbook_ddl
    assert "category = 'handbook'" in handbook_ddl


@pytest.mark.parametrize(
    ("category", "term", "previous_term", "previous_archived"),
    [
        ("handbook", "General", "General", True),
        ("grading_policy", "January 2027", "September 2026", False),
        ("grading_policy", "January 2027", "January 2027", True),
    ],
)
def test_admin_activation_archives_only_the_previous_document_in_scope(
    monkeypatch, category, term, previous_term, previous_archived
):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    document = SimpleNamespace(
        id=uuid.uuid4(),
        title="Student Handbook",
        category=category,
        academic_term=term,
        version=2,
        status="ready",
        is_active=False,
        archived_at=None,
        created_at=None,
        page_count=12,
        chunk_count=4,
        error_message=None,
    )
    previous = SimpleNamespace(
        id=uuid.uuid4(),
        category=category,
        title="Student Handbook",
        version=1,
        academic_term=previous_term,
        is_active=True,
        archived_at=None,
    )

    class FakeDB:
        def get(self, _model, _document_id):
            return document

        def scalars(self, statement):
            if (
                category == "grading_policy"
                and previous_term != term
                and "academic_documents.academic_term" in str(statement)
            ):
                return SimpleNamespace(all=lambda: [])
            return SimpleNamespace(all=lambda: [previous])

        def commit(self):
            pass

        def flush(self):
            pass

        def refresh(self, _document):
            pass

    monkeypatch.setattr(admin_router, "audit", lambda *_args, **_kwargs: None)
    _admin_overrides(user, FakeDB())

    try:
        with TestClient(app) as client:
            activated = client.patch(
                f"/api/admin/academic-documents/{document.id}",
                json={"active": True},
            )
            archived = client.patch(
                f"/api/admin/academic-documents/{document.id}",
                json={"archived": True},
            )
            restored = client.patch(
                f"/api/admin/academic-documents/{document.id}",
                json={"archived": False},
            )
    finally:
        app.dependency_overrides.clear()

    assert activated.status_code == 200
    assert activated.json()["active"] is True
    assert archived.status_code == 200
    assert archived.json()["archived"] is True
    assert archived.json()["active"] is False
    assert restored.status_code == 200
    assert restored.json()["archived"] is False
    assert restored.json()["active"] is False
    assert previous.is_active is (not previous_archived)
    assert (previous.archived_at is not None) is previous_archived


@pytest.mark.parametrize(
    "term",
    ["Sep 2026", "september 2026", "  SEPT\t  2026  "],
)
def test_variant_term_activation_replaces_same_canonical_grading_scope(monkeypatch, term):
    monkeypatch.setenv("VERCEL", "1")
    user = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    document = SimpleNamespace(
        id=uuid.uuid4(),
        title="New Grading Policy",
        category="grading_policy",
        academic_term=term,
        version=2,
        status="ready",
        is_active=False,
        archived_at=None,
        created_at=None,
        page_count=1,
        chunk_count=1,
        error_message=None,
    )
    previous = SimpleNamespace(
        id=uuid.uuid4(),
        category="grading_policy",
        title="Existing Grading Policy",
        version=1,
        academic_term="September 2026",
        is_active=True,
        archived_at=None,
    )

    class FakeDB:
        def get(self, _model, _document_id):
            return document

        def scalars(self, statement):
            params = statement.compile().params
            assert "September 2026" in params.values()
            return SimpleNamespace(all=lambda: [previous])

        def commit(self):
            pass

        def flush(self):
            pass

        def refresh(self, _document):
            pass

    monkeypatch.setattr(admin_router, "audit", lambda *_args, **_kwargs: None)
    _admin_overrides(user, FakeDB())

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/admin/academic-documents/{document.id}",
                json={"active": True},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["academicTerm"] == "September 2026"
    assert document.academic_term == "September 2026"
    assert previous.is_active is False
    assert previous.archived_at is not None


def test_indexer_reuses_failed_document_record_and_rejects_ready_duplicates(monkeypatch):
    failed = SimpleNamespace(
        id=uuid.uuid4(),
        title="Failed Handbook",
        filename="failed.pdf",
        sha256=hashlib.sha256(b"%PDF-1.7 retry indexed service").hexdigest(),
        version=1,
        category="handbook",
        academic_term="General",
        status="failed",
        is_active=False,
        archived_at=None,
        uploaded_by=None,
        page_count=0,
        chunk_count=0,
        error_message="Previous indexing attempt failed.",
    )

    class FakeDB:
        def __init__(self, existing):
            self.existing = existing

        def scalar(self, _statement):
            return 0 if "academic_knowledge_chunks" in str(_statement) else self.existing

        def flush(self):
            pass

        def add_all(self, _rows):
            pass

        def commit(self):
            pass

        def refresh(self, _row):
            pass

        def rollback(self):
            pass

    pdf = b"%PDF-1.7 retry indexed service"
    monkeypatch.setattr(
        "app.services.academic_indexer.extract_pdf_pages",
        lambda _pdf: [ExtractedPage(page_number=1, text="Policy text.")],
    )
    monkeypatch.setattr(
        "app.services.academic_indexer.chunk_academic_pages",
        lambda _pages: [AcademicChunk(0, 1, 1, "Policy text.")],
    )
    monkeypatch.setattr("app.services.academic_indexer.embed_document", lambda _text: [0.0] * 768)
    indexed = index_academic_pdf(
        FakeDB(failed),
        pdf,
        title="Failed Handbook",
        filename="handbook.pdf",
        uploaded_by=uuid.uuid4(),
        version=1,
    )

    assert indexed is failed
    assert failed.status == "ready"
    assert failed.error_message is None

    duplicate_pdf = b"%PDF-1.7 duplicate ready"
    ready = SimpleNamespace(
        id=uuid.uuid4(),
        title="Approved Handbook",
        status="ready",
        sha256=hashlib.sha256(duplicate_pdf).hexdigest(),
    )
    with pytest.raises(ValueError, match="already indexed as 'Approved Handbook'"):
        index_academic_pdf(
            FakeDB(ready),
            duplicate_pdf,
            title="Another title",
            filename="other.pdf",
            uploaded_by=uuid.uuid4(),
        )


def test_indexer_creates_a_new_version_for_same_pdf_replacing_selected_document(
    monkeypatch,
):
    pdf = b"%PDF-1.7 same document content"
    selected = SimpleNamespace(
        id=uuid.uuid4(),
        logical_document_id=None,
        title="Student Handbook",
        filename="handbook.pdf",
        sha256=hashlib.sha256(pdf).hexdigest(),
        version=1,
        category="handbook",
        academic_term="General",
        status="ready",
        is_active=True,
        archived_at=None,
    )
    selected.logical_document_id = selected.id

    class FakeDB:
        def __init__(self):
            self.added = []

        def scalar(self, statement):
            if "academic_knowledge_chunks" in str(statement):
                return 0
            return None

        def add(self, row):
            self.added.append(row)

        def add_all(self, rows):
            self.added.extend(rows)

        def flush(self):
            pass

        def commit(self):
            pass

        def refresh(self, _row):
            pass

        def rollback(self):
            pass

    monkeypatch.setattr(
        "app.services.academic_indexer.extract_pdf_pages",
        lambda _pdf: [ExtractedPage(page_number=1, text="Updated handbook text.")],
    )
    monkeypatch.setattr(
        "app.services.academic_indexer.chunk_academic_pages",
        lambda _pages: [AcademicChunk(0, 1, 1, "Updated handbook text.")],
    )
    monkeypatch.setattr(
        "app.services.academic_indexer.embed_document",
        lambda _text: [0.0] * 768,
    )
    db = FakeDB()

    indexed = index_academic_pdf(
        db,
        pdf,
        title=selected.title,
        filename="handbook-v2.pdf",
        uploaded_by=uuid.uuid4(),
        category=selected.category,
        academic_term=selected.academic_term,
        version=2,
        logical_document_id=selected.id,
        replace_document_id=selected.id,
    )

    assert indexed is db.added[0]
    assert indexed.id != selected.id
    assert indexed.sha256 == selected.sha256
    assert indexed.version == 2
    assert indexed.logical_document_id == selected.id
    assert indexed.status == "ready"
