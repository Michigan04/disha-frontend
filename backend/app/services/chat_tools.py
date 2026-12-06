"""Read-only, identity-scoped data helpers for authenticated MCP tools."""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from . import academics, records, staffdata


def _cgpa_projection(data: dict, ref: dict, courses: list[dict]) -> dict:
    passed_attempts = [attempt for attempt in data["attempts"] if academics.is_pass(attempt)]
    completed_credits = sum(ref["courses"][attempt["courseId"]]["credits"] for attempt in passed_attempts)
    completed_grade_points = sum(
        ref["courses"][attempt["courseId"]]["credits"]
        * ref["gradePoints"].get(attempt["grade"], 0)
        for attempt in passed_attempts
    )
    remaining_courses = [
        {
            "id": course["id"],
            "name": course["name"],
            "credits": course["credits"],
            "predicted_grade": course["predicted_grade"],
        }
        for course in courses
        if course["state"] != "passed"
    ]
    return {
        "completed_credits": completed_credits,
        "completed_weighted_grade_points": completed_grade_points,
        "remaining_courses": remaining_courses,
    }


def _snapshot(db: Session, student: m.Student) -> dict:
    ref = records.reference(db)
    rules = records.current_rules(db)
    student_rows = records.load_students(db, [student.id])
    if not student_rows:
        raise HTTPException(404, "Student record not found.")
    data = student_rows[0]
    meta = records.load_meta(db, student_rows, rules, ref)[data["id"]]
    current = {
        row["course"]["id"]: row
        for row in academics.current_courses(data, ref)
    }

    courses = []
    for row in academics.course_list(data, ref):
        course = row["course"]
        status = row["status"]
        attempt = current.get(course["id"])
        prediction = academics.predict(data, course["id"], attempt["attempt"], ref) if attempt else None
        courses.append({
            "id": course["id"],
            "name": course["name"],
            "credits": course["credits"],
            "state": status["state"],
            "grade": status.get("grade"),
            "failed_attempts": status["fails"],
            "is_current_term": course["id"] in current,
            "predicted_score": prediction["score"] if prediction else None,
            "predicted_grade": prediction["grade"] if prediction else None,
            "guide_available": course["id"] in ref["guides"],
            "study_plan_available": course["id"] in ref["plans"],
        })

    risk = academics.risk_with(data, rules, ref)
    reasons = academics.reasons(data, meta, rules, ref)
    level_rules = ref["levelRules"].get(data["level"], {})
    return {
        "student": {
            "name": data["firstName"],
            "level": data["level"],
            "current_term": data["terms"][-1] if data["terms"] else None,
            "terms_completed": len(data["terms"]),
            "cgpa": academics.cgpa(data, ref),
            "completed": academics.completed(data, ref),
            "milestones": academics.milestones(data, ref, rules.get("milestones")),
            "courses": courses,
            "cgpa_projection": _cgpa_projection(data, ref, courses),
            "support_plan": {
                key: value
                for key, value in (data.get("intervention") or {}).items()
                if key != "link"
            } or None,
        },
        "risk": {
            "level": risk["level"],
            "courses": [
                {"course": row["course"]["name"], "failed_attempts": row["status"]["fails"]}
                for row in risk["courses"]
            ],
            "reasons": [{"key": row["key"], "text": row["text"]} for row in reasons],
        },
        "oppe": [
            {
                "course": ref["courses"][item["courseId"]]["name"],
                "exam": item["title"],
                "date": item["date"],
                "status": academics.oppe_status(item, rules.get("oppeMin")),
                "criteria": item["criteria"],
            }
            for item in data["oppe"]
        ],
        "meetings": [
            {"title": item["title"], "start": item["start"], "link": item["link"]}
            for item in data["meetings"]
        ],
        "program_rules": {
            "version": rules["version"],
            "risk": {"high_fails": rules["highFails"], "low_fails": rules["lowFails"]},
            "oppe_min_assignment_average": rules["oppeMin"],
            "milestones": level_rules.get("milestones", []),
            "term_limit": level_rules.get("limitTerms"),
        },
    }


def get_my_student_snapshot(db: Session, user: m.User) -> dict:
    if records.ROLE_OUT[user.role] != "student":
        raise HTTPException(403, "Student academic tools are only available to students.")
    student = db.scalar(select(m.Student).where(m.Student.user_id == user.id))
    if student is None:
        raise HTTPException(404, "No student record is linked to this account.")
    return _snapshot(db, student)


def _staff_student(db: Session, user: m.User, student_id: str) -> m.Student:
    if records.ROLE_OUT[user.role] not in ("support", "admin"):
        raise HTTPException(403, "Your role cannot access student case details.")
    try:
        student = db.get(m.Student, uuid.UUID(student_id))
    except ValueError:
        student = None
    if student is None:
        raise HTTPException(404, "Student not found.")
    return student


def get_student_risk_snapshot(db: Session, user: m.User, student_id: str) -> dict:
    student = _staff_student(db, user, student_id)
    snapshot = _snapshot(db, student)
    return {"student": snapshot["student"], "risk": snapshot["risk"]}


def get_student_interventions(db: Session, user: m.User, student_id: str) -> list[dict]:
    student = _staff_student(db, user, student_id)
    return staffdata.load_interventions(db, student.id)[-20:]


def get_program_rules(db: Session, level: str | None = None) -> dict:
    ref = records.reference(db)
    if level is not None and level not in ref["levelRules"]:
        raise HTTPException(404, "Academic level not found.")
    rules = records.current_rules(db)
    levels = [level] if level else sorted(ref["levelRules"])
    return {
        "version": rules["version"],
        "risk": {"high_fails": rules["highFails"], "low_fails": rules["lowFails"]},
        "oppe_min_assignment_average": rules["oppeMin"],
        "levels": {
            key: {**ref["levelRules"][key], "milestones": rules["milestones"].get(key, [])}
            for key in levels
        },
        "risk_levels": ref["riskRules"],
        "grade_points": ref["gradePoints"],
    }


def get_my_upcoming_meetings(db: Session, user: m.User) -> list[dict]:
    rows = db.scalars(
        select(m.Meeting)
        .where(m.Meeting.user_id == user.id, m.Meeting.end_at >= m.now_tz())
        .order_by(m.Meeting.start_at)
        .limit(20)
    ).all()
    return [
        {"title": row.title, "start": row.start_at, "end": row.end_at, "link": row.link or ""}
        for row in rows
    ]
