"""Request and response bodies. Field names match what the Vue app sends and reads."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

import re
import uuid

from pydantic import BaseModel, Field, field_validator

Role = Literal["student", "support", "instructor", "admin"]
CaseStatus = Literal["not_contacted", "in_progress", "no_response", "escalated", "resolved"]
ImportCategory = Literal["results", "registrations", "scores"]


EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def normalize_email(value: str) -> str:
    email = value.strip().lower()
    if not email:
        raise ValueError("Enter an email address.")
    if not EMAIL_RE.fullmatch(email):
        raise ValueError("That is not a valid email address.")
    return email


# ---------- Auth ----------

class LoginIn(BaseModel):
    email: str = Field(min_length=1, examples=["admin@disha.demo"])
    password: str = Field(min_length=1, examples=["disha123"])

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        return normalize_email(value)


class UserOut(BaseModel):
    id: str
    email: str
    name: str
    role: Role
    title: str | None = None
    staffId: str | None = Field(None, description="Same as id, for staff accounts")
    studentId: str | None = Field(None, description="The student record, for student accounts")
    courseId: str | None = Field(None, description="Course slug, for instructors")


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class DemoAccount(BaseModel):
    email: str
    name: str
    role: Role
    note: str = ""


class DemoAccountsOut(BaseModel):
    password: str | None = None
    accounts: list[DemoAccount] = []


# ---------- Student ----------

class StudyPlanIn(BaseModel):
    done: list[str] = Field(description='Ticked task keys, "<week>-<task index>"', examples=[["1-0", "1-1"]])


class StudyPlanOut(BaseModel):
    done: list[str] | None = Field(description="null when the student has never ticked a task")


class RegistrationCheckIn(BaseModel):
    courseIds: list[str] = Field(description="Course slugs", examples=[["stats2", "python"]])
    studentId: str | None = Field(None, description="Staff only: check on behalf of this student")
    term: str | None = Field(None, description="Term name; defaults to the active term", examples=["Sep 2026"])


# ---------- Staff ----------

class AssignIn(BaseModel):
    studentIds: list[str] = Field(min_length=1)
    owner: str = Field(description="Staff user id")
    reason: str = Field(min_length=1)


class InterventionIn(BaseModel):
    studentId: str
    courseId: str | None = None
    reason: str = "general"
    type: Literal["call", "email", "meeting", "referral"]
    at: datetime | None = None
    notes: str = Field(min_length=1)
    referralTo: str | None = None
    followUp: datetime | None = None
    outcome: CaseStatus = "in_progress"


class OutcomeIn(BaseModel):
    outcome: CaseStatus


class SharedIn(BaseModel):
    key: str = Field(description="<reason>:<course>:<action>")
    text: str = ""


# ---------- Rules ----------

class MilestoneRule(BaseModel):
    byTerm: int = Field(ge=1)
    courses: int = Field(ge=0)
    projects: int | None = Field(None, ge=0)


class RulesIn(BaseModel):
    highFails: int = Field(ge=1, examples=[2])
    lowFails: int = Field(ge=0, examples=[1])
    oppeMin: float = Field(examples=[40])
    effective: str | None = Field(None, examples=["Sep 2026"])
    milestones: dict[str, list[MilestoneRule]]


class RulesApplyIn(BaseModel):
    rules: RulesIn
    reason: str = Field(min_length=1)


class RiskChange(BaseModel):
    id: str
    name: str
    from_: str = Field(alias="from")
    to: str
    model_config = {"populate_by_name": True}


class RulesPreviewOut(BaseModel):
    problems: list[str]
    changes: list[RiskChange]


# ---------- Admin ----------

class UserPatch(BaseModel):
    role: Role | None = None
    active: bool | None = None


class UserCreate(BaseModel):
    email: str = Field(min_length=1)
    name: str = Field(min_length=1)
    password: str = Field(min_length=6)
    role: Literal["support", "instructor", "admin"]
    title: str | None = None
    capacity: int | None = None
    courseId: str | None = Field(None, description="Course slug, for instructors")

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("Enter a name.")
        return name


class FlagIn(BaseModel):
    flagged: bool


class LlmIn(BaseModel):
    enabled: bool


class AcademicDocumentState(BaseModel):
    active: bool | None = None
    archived: bool | None = None


# ---------- Chat ----------

class ChatIn(BaseModel):
    system: str
    messages: list[dict[str, Any]]
    context: dict[str, Any] = {}
    response_schema: dict[str, Any] = {}
    conversation_id: uuid.UUID | None = None
