import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from app.services import mcp_client
from app.services.mcp_client import MCPToolError, load_chat_context


class FakeSession:
    def __init__(self, _read, _write, tools, results, calls):
        self.tools = tools
        self.results = results
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def initialize(self):
        return None

    async def list_tools(self):
        return SimpleNamespace(tools=[SimpleNamespace(name=name) for name in self.tools])

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return SimpleNamespace(
            isError=False,
            structuredContent=self.results.get(name, {}),
            content=[],
        )


def mock_transport(monkeypatch, tools, results):
    seen = {"calls": []}

    @asynccontextmanager
    async def transport(url, *, headers, timeout, sse_read_timeout):
        seen["connection"] = (url, headers, timeout, sse_read_timeout)
        yield object(), object(), None

    monkeypatch.setattr(mcp_client, "streamablehttp_client", transport)
    monkeypatch.setattr(
        mcp_client,
        "ClientSession",
        lambda read, write: FakeSession(read, write, tools, results, seen["calls"]),
    )
    return seen


def test_student_context_uses_authenticated_mcp_tools(monkeypatch):
    seen = mock_transport(
        monkeypatch,
        {
            "get_program_rules",
            "get_my_academic_summary",
            "get_my_upcoming_meetings",
            "get_student_risk",
            "get_student_interventions",
        },
        {
            "get_program_rules": {"version": "2025"},
            "get_my_academic_summary": {"student": {"cgpa": 8.0}},
            "get_my_upcoming_meetings": [{"title": "Advising"}],
        },
    )

    context = asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp",
        "disha-jwt",
        "student",
        "meetings",
        "When is my next meeting?",
    ))

    assert seen["connection"] == (
        "http://127.0.0.1:8001/mcp",
        {"Authorization": "Bearer disha-jwt"},
        30,
        30,
    )
    assert seen["calls"] == [
        ("get_program_rules", {}),
        ("get_my_academic_summary", {}),
        ("get_my_upcoming_meetings", {}),
    ]
    assert context.data == {
        "program_rules": {"version": "2025"},
        "student": {"cgpa": 8.0},
        "meetings": [{"title": "Advising"}],
    }
    assert context.tools_used == (
        "get_program_rules",
        "get_my_academic_summary",
        "get_my_upcoming_meetings",
    )


def test_student_policy_query_uses_the_academic_knowledge_tool(monkeypatch):
    seen = mock_transport(
        monkeypatch,
        {
            "get_program_rules",
            "get_my_academic_summary",
            "search_academic_knowledge",
        },
        {
            "get_program_rules": {},
            "get_my_academic_summary": {},
            "search_academic_knowledge": {
                "resolved_term": "Sep 2026",
                "documents": [{
                    "title": "September grading policy",
                    "academic_term": "Sep 2026",
                    "content": "The assessment rule.",
                }],
            },
        },
    )

    context = asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp",
        "disha-jwt",
        "student",
        "general",
        "What does the grading policy say for September 2026?",
        term_context="Previous question mentioned Jan 2026.",
    ))

    assert seen["calls"] == [
        ("get_program_rules", {}),
        ("get_my_academic_summary", {}),
        (
            "search_academic_knowledge",
            {
                "query": "What does the grading policy say for September 2026?",
                "term_context": "Previous question mentioned Jan 2026.",
            },
        ),
    ]
    assert context.data["academic_knowledge"]["resolved_term"] == "Sep 2026"


def test_student_current_term_is_passed_to_policy_search_and_prediction_searches_policy(monkeypatch):
    seen = mock_transport(
        monkeypatch,
        {
            "get_program_rules",
            "get_my_academic_summary",
            "search_academic_knowledge",
        },
        {
            "get_program_rules": {},
            "get_my_academic_summary": {
                "student": {"current_term": "September 2026"},
            },
            "search_academic_knowledge": {
                "resolved_term": "September 2026",
                "documents": [],
            },
        },
    )

    context = asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp",
        "disha-jwt",
        "student",
        "prediction",
        "What is my predicted score?",
        term_context="Previous question mentioned January 2026.",
    ))

    assert seen["calls"][-1] == (
        "search_academic_knowledge",
        {
            "query": "What is my predicted score?",
            "term_context": "September 2026",
        },
    )
    assert context.data["academic_knowledge"]["resolved_term"] == "September 2026"


@pytest.mark.parametrize(
    "question",
    ["What are my current courses?", "What are my quiz scores?"],
)
def test_current_course_and_quiz_questions_search_policy_for_student_term(monkeypatch, question):
    seen = mock_transport(
        monkeypatch,
        {
            "get_program_rules",
            "get_my_academic_summary",
            "search_academic_knowledge",
        },
        {
            "get_program_rules": {},
            "get_my_academic_summary": {
                "student": {"current_term": "September 2026"},
            },
            "search_academic_knowledge": {
                "resolved_term": "September 2026",
                "documents": [],
            },
        },
    )

    asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp",
        "disha-jwt",
        "student",
        "general",
        question,
    ))

    assert seen["calls"][-1] == (
        "search_academic_knowledge",
        {"query": question, "term_context": "September 2026"},
    )


@pytest.mark.parametrize(
    "question",
    [
        "How many credits are required for my degree?",
        "What are the degree requirements?",
        "What are the graduation requirements?",
        "What does programme completion require?",
        "What are the eligibility criteria?",
        "What are the prerequisites for this course?",
        "What are the passing criteria?",
        "What is the minimum mark required to pass?",
        "How is assessment weightage assigned?",
        "What are the weightages for my courses?",
        "What does this academic document say about my courses?",
        "According to the September 2026 Grading Document, what are the assessment components and grading rules applicable to my courses?",
        "What does the Student Handbook say about academic integrity?",
        "What are the evaluation rules?",
        "What are the course completion requirements?",
        "What are the academic deadlines?",
    ],
)
def test_academic_rule_queries_use_academic_knowledge_tool(monkeypatch, question):
    seen = mock_transport(
        monkeypatch,
        {
            "get_program_rules",
            "get_my_academic_summary",
            "search_academic_knowledge",
        },
        {
            "get_program_rules": {},
            "get_my_academic_summary": {},
            "search_academic_knowledge": {"resolved_term": None, "documents": []},
        },
    )

    asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp",
        "disha-jwt",
        "student",
        "general",
        question,
    ))

    assert [name for name, _ in seen["calls"]] == [
        "get_program_rules",
        "get_my_academic_summary",
        "search_academic_knowledge",
    ]


def test_academic_intent_uses_document_search_even_without_query_keyword_match(monkeypatch):
    seen = mock_transport(
        monkeypatch,
        {
            "get_program_rules",
            "get_my_academic_summary",
            "search_academic_knowledge",
        },
        {
            "get_program_rules": {},
            "get_my_academic_summary": {},
            "search_academic_knowledge": {"resolved_term": None, "documents": []},
        },
    )

    asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp",
        "disha-jwt",
        "student",
        "academic",
        "Which course rules apply to me?",
    ))

    assert [name for name, _ in seen["calls"]] == [
        "get_program_rules",
        "get_my_academic_summary",
        "search_academic_knowledge",
    ]


@pytest.mark.parametrize(
    "question",
    [
        "What is my current CGPA?",
        "What grade am I predicted to get?",
    ],
)
def test_personal_performance_queries_do_not_use_academic_knowledge_tool(monkeypatch, question):
    seen = mock_transport(
        monkeypatch,
        {"get_program_rules", "get_my_academic_summary"},
        {
            "get_program_rules": {},
            "get_my_academic_summary": {"student": {"cgpa": 8.0}},
        },
    )

    asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp",
        "disha-jwt",
        "student",
        "general",
        question,
    ))

    assert [name for name, _ in seen["calls"]] == [
        "get_program_rules",
        "get_my_academic_summary",
    ]


def test_staff_student_tools_require_staff_role_and_student_uuid(monkeypatch):
    student_id = "12345678-1234-1234-1234-123456789abc"
    seen = mock_transport(
        monkeypatch,
        {
            "get_program_rules",
            "get_my_academic_summary",
            "get_my_upcoming_meetings",
            "get_student_risk",
            "get_student_interventions",
        },
        {
            "get_program_rules": {},
            "get_student_risk": {"risk": {"level": "high"}},
            "get_student_interventions": [{"status": "open"}],
        },
    )

    context = asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp",
        "disha-jwt",
        "support",
        "general",
        f"Review intervention history for {student_id}",
    ))

    assert seen["calls"] == [
        ("get_program_rules", {}),
        ("get_student_risk", {"student_id": student_id}),
        ("get_student_interventions", {"student_id": student_id}),
    ]
    assert context.data["staff_student"] == {"risk": {"level": "high"}}
    assert context.data["staff_interventions"] == [{"status": "open"}]
    assert context.tools_used == (
        "get_program_rules",
        "get_student_risk",
        "get_student_interventions",
    )


def test_student_and_instructor_cannot_trigger_staff_tools(monkeypatch):
    student_id = "12345678-1234-1234-1234-123456789abc"
    seen = mock_transport(
        monkeypatch,
        {"get_program_rules", "get_my_academic_summary", "get_student_risk"},
        {
            "get_program_rules": {},
            "get_my_academic_summary": {
                "student": {},
                "meetings": [{"title": "Expired meeting"}],
            },
        },
    )

    context = asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp", "disha-jwt", "student", "general", student_id,
    ))
    assert [name for name, _ in seen["calls"]] == ["get_program_rules", "get_my_academic_summary"]
    assert "staff_student" not in context.data
    assert "meetings" not in context.data

    seen["calls"].clear()
    asyncio.run(load_chat_context(
        "http://127.0.0.1:8001/mcp", "disha-jwt", "instructor", "general", student_id,
    ))
    assert seen["calls"] == [("get_program_rules", {})]


def test_missing_required_mcp_tool_is_reported(monkeypatch):
    mock_transport(monkeypatch, {"get_program_rules"}, {"get_program_rules": {}})

    with pytest.raises(MCPToolError, match="missing required tools"):
        asyncio.run(load_chat_context(
            "http://127.0.0.1:8001/mcp", "disha-jwt", "student", "general", "How am I doing?",
        ))


def test_remote_mcp_endpoint_requires_https():
    with pytest.raises(MCPToolError, match="HTTPS"):
        asyncio.run(load_chat_context(
            "http://mcp.example.com/mcp", "disha-jwt", "student", "general", "How am I doing?",
        ))


def test_mcp_transport_failure_is_reported(monkeypatch):
    @asynccontextmanager
    async def transport(*_args, **_kwargs):
        raise ExceptionGroup("MCP transport failed", [httpx.ConnectError("offline")])
        yield

    monkeypatch.setattr(mcp_client, "streamablehttp_client", transport)

    with pytest.raises(MCPToolError, match="could not provide academic data"):
        asyncio.run(load_chat_context(
            "http://127.0.0.1:8001/mcp", "disha-jwt", "student", "general", "How am I doing?",
        ))
