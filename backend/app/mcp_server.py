"""Authenticated read-only MCP tools for Disha academic and staff data."""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import TypeVar

import jwt
from fastmcp import FastMCP
from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.server.dependencies import get_access_token
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .config import get_settings
from .database import SessionLocal
from .security import decode_token
from .services import academic_retrieval, records
from .services.chat_tools import (
    get_my_student_snapshot as student_snapshot,
    get_my_upcoming_meetings as upcoming_meetings,
    get_program_rules as program_rules,
    get_student_interventions as student_interventions,
    get_student_risk_snapshot as student_risk_snapshot,
)

Result = TypeVar("Result")


class DishaTokenVerifier(TokenVerifier):
    """Validate Disha JWTs and require the account to remain active."""

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = decode_token(token)
            user_id = uuid.UUID(claims["sub"])
            expires_at = claims["exp"]
            if not isinstance(expires_at, (int, float)):
                return None
        except (jwt.PyJWTError, KeyError, TypeError, ValueError):
            return None

        return await asyncio.to_thread(self._active_access_token, token, user_id, int(expires_at))

    @staticmethod
    def _active_access_token(token: str, user_id: uuid.UUID, expires_at: int) -> AccessToken | None:
        with SessionLocal() as db:
            user = db.scalar(select(m.User).where(m.User.id == user_id, m.User.is_active.is_(True)))
            if user is None:
                return None
            role = records.ROLE_OUT[user.role]

        return AccessToken(
            token=token,
            client_id=str(user_id),
            subject=str(user_id),
            scopes=[role],
            expires_at=expires_at,
            claims={"sub": str(user_id), "role": role},
        )


mcp = FastMCP(
    name="Disha Academic Tools",
    instructions="Authenticated, read-only academic and staff tools. Never expose one student's data to another student.",
    auth=DishaTokenVerifier(),
)


def _with_user(action: Callable[[Session, m.User], Result]) -> Result:
    token = get_access_token()
    if token is None:
        raise PermissionError("A valid Disha bearer token is required.")
    try:
        user_id = uuid.UUID(token.claims["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("The Disha token has no valid user identity.") from exc
    with SessionLocal() as db:
        user = db.scalar(select(m.User).where(m.User.id == user_id, m.User.is_active.is_(True)))
        if user is None:
            raise ValueError("The Disha account is not active.")
        return action(db, user)


@mcp.tool(annotations={"readOnlyHint": True})
def get_my_academic_summary() -> dict:
    """Get your own CGPA, courses, predictions, milestones, risk and OPPE status (students only)."""
    return _with_user(student_snapshot)


@mcp.tool(annotations={"readOnlyHint": True})
def get_my_upcoming_meetings() -> list[dict]:
    """Get upcoming meetings belonging to the authenticated user."""
    return _with_user(lambda db, user: upcoming_meetings(db, user))


@mcp.tool(annotations={"readOnlyHint": True})
def get_program_rules(level: str | None = None) -> dict:
    """Get current risk thresholds, OPPE threshold, grade points and academic milestones."""
    return _with_user(lambda db, _: program_rules(db, level))


@mcp.tool(annotations={"readOnlyHint": True})
def search_academic_knowledge(query: str, term_context: str = "") -> dict:
    """Search active handbook and applicable term-scoped academic documents (students only)."""
    return _with_user(
        lambda db, user: academic_retrieval.search_academic_knowledge(
            db, user, query, term_context
        )
    )


@mcp.tool(annotations={"readOnlyHint": True})
def get_student_risk(student_id: str) -> dict:
    """Get a student's academic risk summary (support staff and administrators only)."""
    return _with_user(lambda db, user: student_risk_snapshot(db, user, student_id))


@mcp.tool(annotations={"readOnlyHint": True})
def get_student_interventions(student_id: str) -> list[dict]:
    """Get recent interventions for a student (support staff and administrators only)."""
    return _with_user(lambda db, user: student_interventions(db, user, student_id))


def main() -> None:
    settings = get_settings()
    mcp.run(transport="http", host=settings.mcp_host, port=settings.mcp_port)


if __name__ == "__main__":
    main()
