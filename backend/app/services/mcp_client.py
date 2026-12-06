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


@dataclass(frozen=True)
class MCPContext:
    data: dict[str, Any]
    tools_used: tuple[str, ...]


STUDENT_ID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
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


async def load_chat_context(url: str, token: str, role: str, intent: str, question: str) -> MCPContext:
    """Retrieve only role-authorized Disha data through MCP."""
    _validate_endpoint(url)
    if not token:
        raise MCPToolError("A signed-in Disha token is required for MCP tools.")

    calls: list[tuple[str, dict[str, Any]]] = [("get_program_rules", {})]
    student_id = STUDENT_ID_RE.search(question)
    if role == "student":
        calls.append(("get_my_academic_summary", {}))
        if intent == "meetings":
            calls.append(("get_my_upcoming_meetings", {}))
    elif role in ("support", "admin") and student_id:
        calls.append(("get_student_risk", {"student_id": student_id.group(0)}))
        if re.search(r"\b(intervention|contact|case history|follow.?up)\b", question, re.IGNORECASE):
            calls.append(("get_student_interventions", {"student_id": student_id.group(0)}))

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

                context: dict[str, Any] = {}
                tools_used = []
                for name, arguments in calls:
                    value = _tool_value(await session.call_tool(name, arguments))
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
                    elif name == "get_student_risk":
                        if not isinstance(value, dict):
                            raise MCPToolError("The MCP student risk tool returned an invalid response.")
                        context["staff_student"] = value
                    elif name == "get_student_interventions":
                        if not isinstance(value, list):
                            raise MCPToolError("The MCP interventions tool returned an invalid response.")
                        context["staff_interventions"] = value
                return MCPContext(context, tuple(tools_used))
    except MCPToolError:
        raise
    except ExceptionGroup as exc:
        raise MCPToolError("The Disha MCP service could not provide academic data.") from exc
    except (McpError, httpx.HTTPError, TimeoutError, OSError, ValueError) as exc:
        raise MCPToolError("The Disha MCP service could not provide academic data.") from exc
