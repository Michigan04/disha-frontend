import pytest

from app.services.academics import predict, reasons

@pytest.mark.parametrize(
    ("score", "expected_grade"),
    [(39.5, "U"), (40, "E"), (59.5, "D"), (60, "C")],
)
def test_prediction_assigns_grade_using_exact_one_decimal_score(score, expected_grade):
    reference = {
        "courses": {"sample": {"id": "sample", "type": "course"}},
        "schemes": {
            "sample": {
                "parts": [{"key": "assignments", "weight": 100}],
                "adjust": 0,
            },
        },
        "gradeBands": [
            {"grade": "S", "min": 90},
            {"grade": "A", "min": 80},
            {"grade": "B", "min": 70},
            {"grade": "C", "min": 60},
            {"grade": "D", "min": 50},
            {"grade": "E", "min": 40},
            {"grade": "U", "min": 0},
        ],
    }

    prediction = predict(
        {"oppe": []},
        "sample",
        {"inProgress": True, "assignmentAvg": score},
        reference,
    )

    assert prediction["score"] == score
    assert prediction["grade"] == expected_grade

@pytest.mark.parametrize(
    ("score", "should_flag"),
    [(39.6, True), (40.0, False)],
)
def test_low_prediction_reason_uses_exact_score(score, should_flag):
    reference = {
        "courses": {
            "sample": {
                "id": "sample",
                "name": "Sample Course",
                "type": "course",
            },
        },
        "levelCourses": {"L1": ["sample"]},
        "schemes": {
            "sample": {
                "parts": [{"key": "assignments", "weight": 100}],
                "adjust": 0,
            },
        },
        "gradeBands": [
            {"grade": "S", "min": 90},
            {"grade": "A", "min": 80},
            {"grade": "B", "min": 70},
            {"grade": "C", "min": 60},
            {"grade": "D", "min": 50},
            {"grade": "E", "min": 40},
            {"grade": "U", "min": 0},
        ],
        "levelRules": {"L1": {"milestones": []}},
    }
    student = {
        "level": "L1",
        "terms": ["Jan 2026"],
        "attempts": [
            {
                "courseId": "sample",
                "term": "Jan 2026",
                "inProgress": True,
                "assignmentAvg": score,
            },
        ],
        "oppe": [],
    }

    result = reasons(
        student,
        {},
        {"highFails": 2, "lowFails": 1},
        reference,
    )

    low_prediction = [
        reason for reason in result
        if reason["key"] == "low_prediction"
    ]

    assert bool(low_prediction) is should_flag

    if should_flag:
        assert low_prediction[0]["observed"] == score