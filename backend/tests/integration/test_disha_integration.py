from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("DISHA_RUN_INTEGRATION") != "1",
        reason="Set DISHA_RUN_INTEGRATION=1 to run live integration tests.",
    ),
]

SEPTEMBER_QUESTION = "What is the assessment weightage for September 2026?"
JANUARY_QUESTION = "What is the grading policy for January 2027?"


@pytest.fixture(scope="session")
def settings():
    from app.config import get_settings

    return get_settings()


@pytest.fixture(scope="session")
def integration_student():
    """Resolve a dedicated active student account; never print its credentials."""
    email = os.getenv("DISHA_INTEGRATION_STUDENT_EMAIL", "").strip()
    if not email:
        pytest.fail(
            "Set DISHA_INTEGRATION_STUDENT_EMAIL to the email of a dedicated "
            "active student account in the test database."
        )

    from sqlalchemy import select

    from app import models as m
    from app.database import SessionLocal

    with SessionLocal() as db:
        user = db.scalar(
            select(m.User).where(
                m.User.email == email,
                m.User.is_active.is_(True),
            )
        )
        if user is None:
            pytest.fail(
                "The configured integration student was not found or is inactive."
            )
        if user.role != m.UserRole.student:
            pytest.fail("DISHA_INTEGRATION_STUDENT_EMAIL must belong to a student account.")

        # Return only stable identity fields; do not return a live ORM object
        # after its session has closed.
        return {"id": str(user.id), "role": user.role}


@pytest.fixture(scope="session")
def student_token(integration_student):
    from app.security import create_token
    from app.services import records

    return create_token(
        integration_student["id"],
        records.ROLE_OUT[integration_student["role"]],
    )


def _assert_live_ollama(settings) -> None:
    if not settings.ollama_model:
        pytest.fail("OLLAMA_MODEL is not configured; refusing to use OpenRouter.")
    try:
        response = httpx.get(
            f"{settings.ollama_url.rstrip('/')}/api/tags",
            timeout=10,
        )
        response.raise_for_status()
        models = response.json().get("models", [])
    except (httpx.HTTPError, ValueError) as exc:
        pytest.fail(f"Ollama is not reachable: {type(exc).__name__}")

    installed = {item.get("name") for item in models}
    if settings.ollama_model not in installed:
        pytest.fail(
            f"Configured Ollama model {settings.ollama_model!r} is not installed. "
            f"Installed models: {sorted(name for name in installed if name)}"
        )


def test_it01_ollama_configured_model_is_reachable(settings):
    """IT-01: the configured local Ollama model is installed and responds."""
    _assert_live_ollama(settings)

    response = httpx.post(
        f"{settings.ollama_url.rstrip('/')}/api/chat",
        json={
            "model": settings.ollama_model,
            "messages": [{"role": "user", "content": "Reply with exactly OLLAMA_INTEGRATION_OK"}],
            "stream": False,
        },
        timeout=120,
    )
    response.raise_for_status()
    payload = response.json()

    assert payload.get("model") == settings.ollama_model
    assert isinstance(payload.get("message", {}).get("content"), str)
    assert payload["message"]["content"].strip()


def test_it02_application_generates_valid_chat_answer_with_ollama(settings):
    """IT-02: application generation uses Ollama and validates the real model output."""
    _assert_live_ollama(settings)

    from app.services.chat_graph import ChatAnswer, _generate_with_ollama

    result = _generate_with_ollama(
        {
            "question": "Explain how a student should use academic guidance to improve their studies.",
            "history": [],
            "context": {},
            "mcp_tools": [],
            "intent": "academic",
        }
    )

    assert result["model_provider"] == "ollama", (
        "The application used a fallback provider instead of Ollama."
    )
    assert result["model_name"] == settings.ollama_model
    assert result["model_endpoint"].rstrip("/").endswith("/api/chat")
    answer = ChatAnswer.model_validate(result["response"])
    assert answer.answer.strip()


@pytest.mark.anyio
async def test_it03_authenticated_mcp_returns_student_and_academic_context(
    settings, student_token
):
    """IT-03: real MCP HTTP server authenticates a student JWT and serves scoped tools."""
    from app.services.mcp_client import load_chat_context

    context = await load_chat_context(
        settings.mcp_url,
        student_token,
        "student",
        "academic",
        SEPTEMBER_QUESTION,
    )

    assert "get_program_rules" in context.tools_used
    assert "get_my_academic_summary" in context.tools_used
    assert "search_academic_knowledge" in context.tools_used
    assert isinstance(context.data.get("program_rules"), dict)
    assert isinstance(context.data.get("cgpa"), (int, float)) or (
        "student" in context.data or "courses" in context.data
    )

    academic = context.data.get("academic_knowledge")
    assert isinstance(academic, dict)
    assert academic.get("grading_policy_available") is True


def test_it04_postgres_pgvector_retrieves_correct_term_scoped_documents():
    """IT-04: live pgvector retrieval includes September policy and excludes it for January."""
    from app.database import SessionLocal
    from app.services.academic_retrieval import retrieve_active_academic_knowledge

    with SessionLocal() as db:
        september = retrieve_active_academic_knowledge(db, SEPTEMBER_QUESTION)
        january = retrieve_active_academic_knowledge(db, JANUARY_QUESTION)

    assert september.get("resolved_term") == "September 2026"
    assert september.get("grading_policy_available") is True
    september_docs = september.get("documents", [])
    assert september_docs, "No academic chunks were retrieved for September 2026."
    assert any(
        "September Grading Document" in str(doc.get("title", ""))
        or doc.get("academic_term") == "September 2026"
        or doc.get("term") == "September 2026"
        for doc in september_docs
    ), "September grading-policy chunks were not present in retrieved results."

    assert january.get("resolved_term") == "January 2027"
    assert january.get("grading_policy_available") is False
    january_docs = january.get("documents", [])
    assert all(
        doc.get("academic_term", doc.get("term")) != "September 2026"
        for doc in january_docs
    ), "September 2026 grading content leaked into January 2027 retrieval."


@pytest.mark.anyio
async def test_it05_end_to_end_langgraph_mcp_rag_and_ollama(
    settings, student_token
):
    """IT-05: real chat graph calls MCP/RAG, then generates a validated Ollama answer."""
    from app.services.chat_graph import ChatAnswer, build_chat_graph
    from app.services.mcp_client import load_chat_context

    async def mcp_context_loader(intent: str):
        return await load_chat_context(
            settings.mcp_url,
            student_token,
            "student",
            intent,
            SEPTEMBER_QUESTION,
        )

    graph = build_chat_graph()
    result = await graph.ainvoke(
        {
            "question": SEPTEMBER_QUESTION,
            "history": [],
            "context": {},
            "mcp_tools": [],
        },
        config={
            "configurable": {
                "mcp_context_loader": mcp_context_loader,
            }
        },
    )
    print("\nIT-05 DIAGNOSTICS:", {
    key: result.get(key)
    for key in (
        "intent",
        "model_provider",
        "mcp_tools",
        "generation_error",
        "validation_error",
        "fallback_reason",
    )
    })
    assert result.get("model_provider") == "ollama", (
        "End-to-end chat did not finish with Ollama; fallback is not an integration pass."
    )
    assert result.get("model_name") == settings.ollama_model
    assert "search_academic_knowledge" in result.get("mcp_tools", [])

    academic = result.get("context", {}).get("academic_knowledge")
    assert isinstance(academic, dict)
    assert academic.get("grading_policy_available") is True

    response: Any = result.get("response")
    answer = ChatAnswer.model_validate(response)
    assert answer.answer.strip()

