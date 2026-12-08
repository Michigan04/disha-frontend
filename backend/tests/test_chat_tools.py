
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
import uuid

from app import models as m
from app.services import chat_tools
from app.services.chat_tools import _cgpa_projection
from app.services import records


def test_cgpa_projection_uses_weighted_passes_and_only_unpassed_level_courses():
    data = {
        "attempts": [
            {"courseId": "passed-course", "grade": "A"},
            {"courseId": "failed-course", "grade": "U"},
            {"courseId": "in-progress-course", "inProgress": True},
        ],
    }
    ref = {
        "courses": {
            "passed-course": {"credits": 4},
            "failed-course": {"credits": 4},
            "in-progress-course": {"credits": 2},
        },
        "gradePoints": {"A": 9, "U": 0},
    }
    courses = [
        {"id": "passed-course", "name": "Completed", "credits": 4, "state": "passed", "predicted_grade": None},
        {"id": "failed-course", "name": "Retake", "credits": 4, "state": "not_cleared", "predicted_grade": None},
        {"id": "in-progress-course", "name": "Current", "credits": 2, "state": "in_progress", "predicted_grade": "B"},
    ]

    projection = _cgpa_projection(data, ref, courses)

    assert projection == {
        "completed_credits": 4,
        "completed_weighted_grade_points": 36,
        "remaining_courses": [
            {"id": "failed-course", "name": "Retake", "credits": 4, "predicted_grade": None},
            {"id": "in-progress-course", "name": "Current", "credits": 2, "predicted_grade": "B"},
        ],
    }


def test_program_rules_include_student_support_by_risk(monkeypatch):
    support_rules = {
        "high": {"support": "Instructor support"},
        "low": {"support": "Guidance from past students"},
        "none": {"support": ""},
    }
    monkeypatch.setattr(chat_tools.records, "reference", lambda _db: {
        "levelRules": {},
        "riskRules": support_rules,
        "gradePoints": {},
    })
    monkeypatch.setattr(chat_tools.records, "current_rules", lambda _db: {
        "version": 1,
        "highFails": 2,
        "lowFails": 1,
        "oppeMin": 40,
        "milestones": {},
    })

    result = chat_tools.get_program_rules(object())

    assert result["risk_levels"] == support_rules


def test_student_snapshot_exposes_recorded_scores_without_generic_stats2_prediction(monkeypatch):
    student_id = "student-1"
    course = {
        "id": "stats2",
        "name": "Statistics for Data Science II",
        "credits": 4,
        "type": "course",
    }
    attempt = {
        "courseId": "stats2",
        "term": "September 2026",
        "inProgress": True,
        "assignmentAvg": 78,
        "assignmentAverageRecorded": 77.5,
        "assignmentCount": 2,
        "quiz1": 60,
        "oppe1": 65,
    }
    scheme = {
        "parts": [
            {"key": "assignments", "weight": 10},
            {"key": "quiz1", "weight": 20},
            {"key": "quiz2", "weight": 20},
            {"key": "endterm", "weight": 50},
        ],
        "adjust": -2,
        "classAvg": 70,
    }
    reference = {
        "courses": {"stats2": course},
        "schemes": {"stats2": scheme},
        "defaultScheme": None,
        "defaultOppeScheme": None,
        "gradeBands": [
            {"grade": "A", "min": 80},
            {"grade": "B", "min": 70},
            {"grade": "C", "min": 60},
            {"grade": "U", "min": 0},
        ],
        "gradePoints": {},
        "levelRules": {},
        "guides": {},
        "plans": {},
    }
    record = {
        "id": student_id,
        "firstName": "Student",
        "level": "foundation",
        "terms": ["September 2026"],
        "attempts": [attempt],
        "oppe": [],
        "meetings": [],
    }
    monkeypatch.setattr(chat_tools.records, "reference", lambda _db: reference)
    monkeypatch.setattr(chat_tools.records, "current_rules", lambda _db: {
        "version": 1,
        "highFails": 2,
        "lowFails": 1,
        "oppeMin": 40,
        "milestones": {},
    })
    monkeypatch.setattr(chat_tools.records, "load_students", lambda *_args: [record])
    monkeypatch.setattr(
        chat_tools.records,
        "load_meta",
        lambda *_args: {student_id: {}},
    )
    monkeypatch.setattr(
        chat_tools.academics,
        "current_courses",
        lambda *_args: [{"course": course, "attempt": attempt}],
    )
    monkeypatch.setattr(
        chat_tools.academics,
        "course_list",
        lambda *_args: [{"course": course, "status": {"state": "in_progress", "fails": 0}}],
    )
    monkeypatch.setattr(chat_tools.academics, "risk_with", lambda *_args: {"level": "none", "courses": []})
    monkeypatch.setattr(chat_tools.academics, "reasons", lambda *_args: [])
    monkeypatch.setattr(chat_tools.academics, "cgpa", lambda *_args: 0)
    monkeypatch.setattr(chat_tools.academics, "completed", lambda *_args: [])
    monkeypatch.setattr(chat_tools.academics, "milestones", lambda *_args: [])

    snapshot = chat_tools._snapshot(object(), SimpleNamespace(id=student_id))
    course_result = snapshot["student"]["courses"][0]

    # Statistics II must not use the generic weighted prediction scheme.
    assert course_result["predicted_score"] is None
    assert course_result["predicted_grade"] is None

    # Actual recorded assessment values must remain available.
    assert course_result["recorded_assessments"] == {
        "term": "September 2026",
        "assignment_average": 77.5,
        "assignment_count": 2,
        "quiz1": 60,
        "quiz2": None,
        "endterm": None,
        "other_scores": {"oppe1": 65},
    }

    # The generic scheme must not be exposed as the official Stats II policy.
    provenance = course_result["prediction_provenance"]
    assert provenance["status"] == "not_calculated"
    assert "generic prediction scheme" in provenance["reason"]
    assert "Missing components must not be estimated." in provenance["reason"]


def test_record_loader_preserves_precise_assignment_average_without_changing_prediction_input(monkeypatch):
    student_id = uuid.uuid4()
    user_id = uuid.uuid4()
    term_id = uuid.uuid4()
    course_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    student = SimpleNamespace(
        id=student_id,
        user_id=user_id,
        student_identifier="S1",
        full_name="Test Student",
        academic_level=SimpleNamespace(value="foundation"),
        program_name="Program",
        admitted_term="Sep 2026",
        updated_at=now,
    )
    term = SimpleNamespace(
        id=term_id,
        name="Sep 2026",
        start_date=date(2026, 9, 1),
        is_active=True,
    )
    course = SimpleNamespace(id=course_id, slug="stats2", sequence_order=1)
    registration = SimpleNamespace(
        student_id=student_id,
        academic_term_id=term_id,
        course_id=course_id,
        status=m.RegistrationStatus.approved,
        created_at=now,
    )
    scores = [
        SimpleNamespace(
            student_id=student_id,
            course_id=course_id,
            academic_term_id=term_id,
            kind="assignment",
            week=1,
            score=Decimal("77.00"),
            recorded_at=now,
        ),
        SimpleNamespace(
            student_id=student_id,
            course_id=course_id,
            academic_term_id=term_id,
            kind="assignment",
            week=2,
            score=Decimal("78.00"),
            recorded_at=now,
        ),
    ]

    class FakeDB:
        info = {}

        def scalars(self, statement):
            entity = statement.column_descriptions[0]["entity"]
            values = {
                m.Student: [student],
                m.AcademicTerm: [term],
                m.Course: [course],
                m.CourseResult: [],
                m.Registration: [registration],
                m.AssessmentScore: scores,
                m.Meeting: [],
            }
            return SimpleNamespace(all=lambda: values[entity])

        def execute(self, _statement):
            return SimpleNamespace(all=lambda: [])

    monkeypatch.setattr(records, "get_setting", lambda _db, _key, default=None: default)
    monkeypatch.setattr(records, "_support_cards", lambda *_args: {})

    attempt = records.load_students(FakeDB(), [student_id])[0]["attempts"][0]

    assert attempt["assignmentAverageRecorded"] == 77.5
    assert attempt["assignmentCount"] == 2
    assert attempt["assignmentAvg"] == 78