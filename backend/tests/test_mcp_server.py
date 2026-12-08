import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import models as m
from app.mcp_server import DishaTokenVerifier, mcp
from app.services.chat_tools import get_my_student_snapshot, get_student_risk_snapshot


def test_student_cannot_read_staff_student_risk():
    user = SimpleNamespace(role=m.UserRole.student)

    with pytest.raises(HTTPException) as error:
        get_student_risk_snapshot(None, user, "not-a-student-id")

    assert error.value.status_code == 403


def test_non_student_cannot_use_student_only_summary():
    user = SimpleNamespace(role=m.UserRole.admin)

    with pytest.raises(HTTPException) as error:
        get_my_student_snapshot(None, user)

    assert error.value.status_code == 403


def test_mcp_exposes_only_read_only_tools_without_identity_arguments():
    tools = asyncio.run(mcp.get_tools())

    assert set(tools) == {
        "get_my_academic_summary",
        "get_my_upcoming_meetings",
        "get_program_rules",
        "search_academic_knowledge",
        "get_student_risk",
        "get_student_interventions",
    }
    assert all(tool.annotations.readOnlyHint for tool in tools.values())
    assert "token" not in tools["get_my_academic_summary"].parameters["properties"]


def test_mcp_verifier_rejects_invalid_tokens():
    assert asyncio.run(DishaTokenVerifier().verify_token("not-a-jwt")) is None
