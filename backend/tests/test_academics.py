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


def test_prediction_exposes_recorded_and_estimated_component_contributions():
    reference = {
        "courses": {"sample": {"id": "sample", "type": "course"}},
        "schemes": {
            "sample": {
                "parts": [
                    {"key": "assignments", "weight": 10},
                    {"key": "quiz1", "weight": 20},
                    {"key": "quiz2", "weight": 20},
                    {"key": "endterm", "weight": 50},
                ],
                "adjust": -2,
            },
        },
        "gradeBands": [
            {"grade": "A", "min": 80},
            {"grade": "B", "min": 70},
            {"grade": "C", "min": 60},
            {"grade": "U", "min": 0},
        ],
    }

    prediction = predict(
        {"oppe": []},
        "sample",
        {
            "inProgress": True,
            "assignmentAvg": 78,
            "assignmentAverageRecorded": 77.5,
            "quiz1": 60,
            "quiz2": None,
            "endterm": None,
        },
        reference,
    )

    assert prediction["score"] == 67.3
    assert prediction["provenance"]["expected_score_for_missing_assessments"] == pytest.approx(67.9)
    assert prediction["provenance"]["expected_score_formula"] == (
        "clamp(0.55 * assignmentAvg + 0.45 * quiz1 + adjust, 0, 100)"
    )
    assert prediction["provenance"]["adjustment"] == -2
    assert prediction["provenance"]["weighted_total_before_clamp"] == pytest.approx(67.33)
    assert prediction["provenance"]["clamped_weighted_total"] == pytest.approx(67.33)
    assert prediction["provenance"]["components"] == [
        {
            "key": "assignments",
            "weight_percent": 10,
            "recorded_score": 77.5,
            "used_score": 78,
            "status": "recorded",
            "weighted_contribution": 7.8,
            "assumption": "The prediction engine uses the rounded assignmentAvg value.",
        },
        {
            "key": "quiz1",
            "weight_percent": 20,
            "recorded_score": 60,
            "used_score": 60,
            "status": "recorded",
            "weighted_contribution": 12,
            "assumption": None,
        },
        {
            "key": "quiz2",
            "weight_percent": 20,
            "recorded_score": None,
            "used_score": pytest.approx(67.9),
            "status": "estimated",
            "weighted_contribution": pytest.approx(13.58),
            "assumption": "clamp(0.55 * assignmentAvg + 0.45 * quiz1 + adjust, 0, 100)",
        },
        {
            "key": "endterm",
            "weight_percent": 50,
            "recorded_score": None,
            "used_score": pytest.approx(67.9),
            "status": "estimated",
            "weighted_contribution": pytest.approx(33.95),
            "assumption": "clamp(0.55 * assignmentAvg + 0.45 * quiz1 + adjust, 0, 100)",
        },
    ]


def test_missing_quiz_one_uses_the_existing_fallback_estimate():
    reference = {
        "courses": {"sample": {"id": "sample", "type": "course"}},
        "schemes": {
            "sample": {
                "parts": [
                    {"key": "assignments", "weight": 50},
                    {"key": "quiz1", "weight": 50},
                ],
                "adjust": -2,
            },
        },
        "gradeBands": [{"grade": "C", "min": 0}],
    }

    prediction = predict(
        {"oppe": []},
        "sample",
        {"inProgress": True, "assignmentAvg": 75},
        reference,
    )

    assert prediction["provenance"]["expected_score_for_missing_assessments"] == 69
    assert prediction["provenance"]["expected_score_formula"] == (
        "clamp(assignmentAvg + adjust - 4, 0, 100)"
    )
    assert prediction["provenance"]["components"][1]["status"] == "estimated"
    assert prediction["provenance"]["components"][1]["used_score"] == 69