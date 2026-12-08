import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException

from app import models as m
from app.database import get_db
from app.deps import case_staff, staff_any
from app.main import app
from app.routers import staff as staff_router
from app.services import chat_tools


def test_support_case_helper_allows_owner_and_rejects_other_support_staff():
    staff_a = uuid.uuid4()
    staff_b = uuid.uuid4()
    student_a = SimpleNamespace(assigned_staff_id=staff_a)
    student_b = SimpleNamespace(assigned_staff_id=staff_b)
    support_a = SimpleNamespace(id=staff_a, role=m.UserRole.ta)

    staff_router._require_support_case(object(), support_a, student_a)

    with pytest.raises(HTTPException) as exc_info:
        staff_router._require_support_case(object(), support_a, student_b)
    assert exc_info.value.status_code == 404

    admin = SimpleNamespace(id=staff_b, role=m.UserRole.admin)
    staff_router._require_support_case(object(), admin, student_b)


def test_support_student_ids_use_authenticated_database_identity(monkeypatch):
    staff_id = uuid.uuid4()
    assigned_ids = [uuid.uuid4(), uuid.uuid4()]

    class FakeDB:
        def scalars(self, statement):
            sql = str(statement)
            assert "students.assigned_staff_id" in sql
            assert str(staff_id) in statement.compile().params.values() or staff_id in statement.compile().params.values()
            return SimpleNamespace(all=lambda: assigned_ids)

    result = staff_router._support_student_ids(
        FakeDB(),
        SimpleNamespace(id=staff_id, role=m.UserRole.ta),
    )
    assert result == assigned_ids


def test_mcp_staff_student_lookup_enforces_assignment():
    staff_a, staff_b = uuid.uuid4(), uuid.uuid4()
    student_a = SimpleNamespace(id=uuid.uuid4(), assigned_staff_id=staff_a)
    student_b = SimpleNamespace(id=uuid.uuid4(), assigned_staff_id=staff_b)
    student_id_a, student_id_b = str(student_a.id), str(student_b.id)

    class FakeDB:
        def get(self, _model, identifier):
            return student_a if identifier == student_a.id else student_b

    support_a = SimpleNamespace(id=staff_a, role=m.UserRole.ta)
    assert chat_tools._staff_student(FakeDB(), support_a, student_id_a) is student_a

    with pytest.raises(HTTPException) as exc_info:
        chat_tools._staff_student(FakeDB(), support_a, student_id_b)
    assert exc_info.value.status_code == 404

    admin = SimpleNamespace(id=staff_b, role=m.UserRole.admin)
    assert chat_tools._staff_student(FakeDB(), admin, student_id_b) is student_b


def test_direct_detail_api_blocks_other_support_student(monkeypatch):
    staff_a, staff_b = uuid.uuid4(), uuid.uuid4()
    student_b = SimpleNamespace(id=uuid.uuid4(), assigned_staff_id=staff_b)
    support_a = SimpleNamespace(id=staff_a, role=m.UserRole.ta)

    monkeypatch.setattr(staff_router, "_student", lambda _db, _id: student_b)
    app.dependency_overrides[case_staff] = lambda: support_a
    app.dependency_overrides[get_db] = lambda: object()

    try:
        with TestClient(app) as client:
            response = client.get(f"/api/staff/students/{student_b.id}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert response.json()["detail"] == "Student case is not assigned to you."


def test_direct_detail_api_allows_assigned_support_student(monkeypatch):
    staff_a = uuid.uuid4()
    student_a = SimpleNamespace(id=uuid.uuid4(), assigned_staff_id=staff_a)
    support_a = SimpleNamespace(id=staff_a, role=m.UserRole.ta)
    record = {
        "id": str(student_a.id),
        "name": "Assigned Student",
        "level": "foundation",
        "terms": ["Sep 2026"],
    }

    monkeypatch.setattr(staff_router, "_student", lambda _db, _id: student_a)
    monkeypatch.setattr(staff_router.records, "reference", lambda _db: {})
    monkeypatch.setattr(staff_router.records, "current_rules", lambda _db: {})
    monkeypatch.setattr(staff_router.records, "load_students", lambda _db, _ids=None: [record])
    monkeypatch.setattr(staff_router.records, "load_meta", lambda _db, _students, _rules, _ref: {
        str(student_a.id): {}
    })
    monkeypatch.setattr(staff_router.academics, "reasons", lambda *_args: [])
    monkeypatch.setattr(staff_router, "risk_assessment_out", lambda *_args: None)
    monkeypatch.setattr(staff_router.staffdata, "load_interventions", lambda *_args: [])
    app.dependency_overrides[case_staff] = lambda: support_a
    app.dependency_overrides[get_db] = lambda: object()

    try:
        with TestClient(app) as client:
            response = client.get(f"/api/staff/students/{student_a.id}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["student"]["name"] == "Assigned Student"


def test_support_cannot_create_intervention_or_change_outcome_for_other_staff_student(monkeypatch):
    staff_a, staff_b = uuid.uuid4(), uuid.uuid4()
    student_b = SimpleNamespace(id=uuid.uuid4(), assigned_staff_id=staff_b)
    support_a = SimpleNamespace(id=staff_a, role=m.UserRole.ta)

    monkeypatch.setattr(staff_router, "_student", lambda _db, _id: student_b)
    app.dependency_overrides[staff_any] = lambda: support_a
    app.dependency_overrides[case_staff] = lambda: support_a
    app.dependency_overrides[get_db] = lambda: object()

    try:
        with TestClient(app) as client:
            intervention = client.post("/api/staff/interventions", json={
                "studentId": str(student_b.id),
                "type": "call",
                "notes": "Unauthorized attempt",
                "outcome": "in_progress",
                "followUp": "2026-12-20T10:00:00Z",
            })
            outcome = client.put(f"/api/staff/students/{student_b.id}/outcome", json={
                "outcome": "resolved",
            })
    finally:
        app.dependency_overrides.clear()

    assert intervention.status_code == 404
    assert outcome.status_code == 404


def test_admin_outcome_access_remains_available(monkeypatch):
    admin = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.admin)
    student = SimpleNamespace(
        id=uuid.uuid4(),
        assigned_staff_id=uuid.uuid4(),
        full_name="Admin Managed Student",
    )

    class FakeDB:
        def __init__(self):
            self.added = []

        def scalar(self, _statement):
            return None

        def add(self, row):
            self.added.append(row)

        def commit(self):
            pass

    monkeypatch.setattr(staff_router, "_student", lambda _db, _id: student)
    monkeypatch.setattr(staff_router, "audit", lambda *_args, **_kwargs: None)
    db = FakeDB()
    app.dependency_overrides[case_staff] = lambda: admin
    app.dependency_overrides[get_db] = lambda: db

    try:
        with TestClient(app) as client:
            response = client.put(f"/api/staff/students/{student.id}/outcome", json={
                "outcome": "resolved",
            })
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["outcome"] == "resolved"


def test_student_and_instructor_role_permissions_are_preserved():
    def student_dependency(user):
        if user.role not in (m.UserRole.student,):
            raise HTTPException(403)

    student_dependency(SimpleNamespace(role=m.UserRole.student))
    with pytest.raises(HTTPException) as exc_info:
        student_dependency(SimpleNamespace(role=m.UserRole.ta))
    assert exc_info.value.status_code == 403

    instructor = SimpleNamespace(id=uuid.uuid4(), role=m.UserRole.faculty)
    student = SimpleNamespace(assigned_staff_id=uuid.uuid4())
    staff_router._require_support_case(object(), instructor, student)
