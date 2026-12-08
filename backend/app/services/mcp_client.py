"""MCP client calls used by Disha's LangGraph chat workflow."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.exceptions import McpError
from mcp.types import TextContent


class MCPToolError(RuntimeError):
    """The authenticated MCP server could not provide the requested context."""


class MCPUnavailable(MCPToolError):
    """The MCP server could not be reached at all (not running, or no server on Vercel)."""


@dataclass(frozen=True)
class MCPContext:
    data: dict[str, Any]
    tools_used: tuple[str, ...]


STUDENT_ID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
ACADEMIC_DOCUMENT_QUERY = re.compile(
    r"\b(?:handbook|document|pdf|grading|polic(?:y|ies)|guidelines?|rubric|marking|"
    r"assessment|evaluation|weightages?|weightings?|exam|examination|assignments?|"
    r"attendance|academic integrity|credits?|degree\s+requirements?|graduation|"
    r"program(?:me)?\s+completion|course\s+completion|eligibility|eligible|"
    r"prerequisites?|passing\s+criteria|pass(?:ing)?\s+(?:criteria|requirements?|marks?)|"
    r"minimum\s+(?:marks?|scores?|grades?)|academic\s+deadlines?|"
    # programme rules the handbook and grading document answer
    r"graded|drop(?:ping)?|withdraw(?:al)?|fees?|refunds?|scholarships?|waivers?|"
    r"repeat(?:ing)?|improvement|make-?up|end[- ]term|oppe|qualifier|registration|register|"
    r"foundation|diploma|certificate|deadlines?|proctor(?:ed|ing)?|viva|readmission|"
    r"my\s+(?:(?:current|this[- ]term)\s+)?"
    r"(?:courses?|quiz(?:zes)?(?:\s+(?:scores?|marks?))?|scores?|marks?))\b",
    re.IGNORECASE,
)


def _validate_endpoint(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise MCPToolError("Remote MCP endpoints must use HTTPS.")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise MCPToolError("The configured MCP endpoint is not a valid HTTP URL.")


def _tool_value(result) -> Any:
    if result.isError:
        message = next(
            (block.text for block in result.content if isinstance(block, TextContent)),
            "The MCP tool returned an error.",
        )
        raise MCPToolError(message)
    if result.structuredContent is not None:
        return result.structuredContent
    for block in result.content:
        if isinstance(block, TextContent):
            try:
                return json.loads(block.text)
            except json.JSONDecodeError:
                continue
    raise MCPToolError("The MCP tool returned no structured data.")


def plan_tool_calls(role: str, intent: str, question: str, term_context: str = "") -> list[tuple[str, dict[str, Any]]]:
    """Which read-only tools a chat question needs, given the asker's role."""
    calls: list[tuple[str, dict[str, Any]]] = [("get_program_rules", {})]
    student_id = STUDENT_ID_RE.search(question)
    if role == "student":
        calls.append(("get_my_academic_summary", {}))
        if intent in ("academic", "prediction") or ACADEMIC_DOCUMENT_QUERY.search(question):
            calls.append((
                "search_academic_knowledge",
                {"query": question, "term_context": term_context},
            ))
        if intent == "meetings":
            calls.append(("get_my_upcoming_meetings", {}))
    elif role in ("support", "admin") and student_id:
        calls.append(("get_student_risk", {"student_id": student_id.group(0)}))
        if re.search(r"\b(intervention|contact|case history|follow.?up)\b", question, re.IGNORECASE):
            calls.append(("get_student_interventions", {"student_id": student_id.group(0)}))
    return calls


async def run_tool_calls(calls, invoke) -> MCPContext:
    """Run the planned calls through `invoke(name, arguments)` and assemble the context.

    `invoke` is either an MCP session (local development, separate MCP server) or a
    direct in-process call (Vercel, where no MCP server runs). Both apply the same checks.
    """
    context: dict[str, Any] = {}
    tools_used = []
    for name, arguments in calls:
        if name == "search_academic_knowledge":
            student = context.get("student", {})
            current_term = student.get("current_term") if isinstance(student, dict) else None
            arguments = {
                **arguments,
                "term_context": (
                    current_term
                    if isinstance(current_term, str) and current_term.strip()
                    else arguments.get("term_context", "")
                ),
            }
        value = await invoke(name, arguments)
        tools_used.append(name)
        if name == "get_program_rules":
            if not isinstance(value, dict):
                raise MCPToolError("The MCP program rules tool returned an invalid response.")
            context["program_rules"] = value
        elif name == "get_my_academic_summary":
            if not isinstance(value, dict):
                raise MCPToolError("The MCP academic summary tool returned an invalid response.")
            context.update({
                key: item for key, item in value.items()
                if key not in ("program_rules", "meetings")
            })
        elif name == "get_my_upcoming_meetings":
            if not isinstance(value, list):
                raise MCPToolError("The MCP meetings tool returned an invalid response.")
            context["meetings"] = value
        elif name == "search_academic_knowledge":
            if (
                not isinstance(value, dict)
                or not isinstance(value.get("documents"), list)
                or (
                    value.get("resolved_term") is not None
                    and not isinstance(value.get("resolved_term"), str)
                )
            ):
                raise MCPToolError("The MCP academic knowledge tool returned an invalid response.")
            context["academic_knowledge"] = value
        elif name == "get_student_risk":
            if not isinstance(value, dict):
                raise MCPToolError("The MCP student risk tool returned an invalid response.")
            context["staff_student"] = value
        elif name == "get_student_interventions":
            if not isinstance(value, list):
                raise MCPToolError("The MCP interventions tool returned an invalid response.")
            context["staff_interventions"] = value
    return MCPContext(context, tuple(tools_used))


async def load_chat_context(
    url: str,
    token: str,
    role: str,
    intent: str,
    question: str,
    term_context: str = "",
) -> MCPContext:
    """Retrieve only role-authorized Disha data through MCP."""
    _validate_endpoint(url)
    if not token:
        raise MCPToolError("A signed-in Disha token is required for MCP tools.")

    calls = plan_tool_calls(role, intent, question, term_context)
    try:
        async with streamablehttp_client(
            url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
            sse_read_timeout=30,
        ) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                available = {tool.name for tool in (await session.list_tools()).tools}
                missing = [name for name, _ in calls if name not in available]
                if missing:
                    raise MCPToolError(f"The MCP server is missing required tools: {', '.join(missing)}.")

                async def invoke(name, arguments):
                    return _tool_value(await session.call_tool(name, arguments))

                return await run_tool_calls(calls, invoke)
    except MCPToolError:
        raise
    except ExceptionGroup as exc:
        raise MCPUnavailable("The Disha MCP service could not provide academic data.") from exc
    except (McpError, httpx.HTTPError, TimeoutError, OSError, ValueError) as exc:
        raise MCPUnavailable("The Disha MCP service could not provide academic data.") from exc


async def load_chat_context_in_process(
    user_id: str,
    role: str,
    intent: str,
    question: str,
    term_context: str = "",
) -> MCPContext:
    """The same tools and checks, called directly instead of over MCP.

    Used on Vercel (no MCP server can run beside a serverless function) and when the
    local MCP server is not running. Each call opens its own read-only session, like
    the MCP server does, and acts as the signed-in user.
    """
    import asyncio
    import uuid

    from sqlalchemy import select

    from .. import models as m
    from ..database import SessionLocal
    from . import academic_retrieval, chat_tools

    tools = {
        "get_program_rules": lambda db, user, a: chat_tools.get_program_rules(db, a.get("level")),
        "get_my_academic_summary": lambda db, user, a: chat_tools.get_my_student_snapshot(db, user),
        "get_my_upcoming_meetings": lambda db, user, a: chat_tools.get_my_upcoming_meetings(db, user),
        "search_academic_knowledge": lambda db, user, a: academic_retrieval.search_academic_knowledge(
            db, user, a["query"], a.get("term_context", "")),
        "get_student_risk": lambda db, user, a: chat_tools.get_student_risk_snapshot(db, user, a["student_id"]),
        "get_student_interventions": lambda db, user, a: chat_tools.get_student_interventions(db, user, a["student_id"]),
    }

    def call(name, arguments):
        with SessionLocal() as db:
            user = db.scalar(select(m.User).where(m.User.id == uuid.UUID(user_id), m.User.is_active.is_(True)))
            if user is None:
                raise MCPToolError("The Disha account is not active.")
            try:
                return tools[name](db, user, arguments)
            except Exception as exc:  # same message the MCP server would give
                detail = getattr(exc, "detail", None) or str(exc) or type(exc).__name__
                raise MCPToolError(str(detail)) from exc

    async def invoke(name, arguments):
        return await asyncio.to_thread(call, name, arguments)

    return await run_tool_calls(plan_tool_calls(role, intent, question, term_context), invoke)
