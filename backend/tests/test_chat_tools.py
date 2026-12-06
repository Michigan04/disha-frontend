from app.services import chat_tools
from app.services.chat_tools import _cgpa_projection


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
