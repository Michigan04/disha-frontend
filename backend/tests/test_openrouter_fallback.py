import json

import httpx
import pytest
from pydantic import SecretStr

from app.services import chat_graph as chat_graph_module
from app.services.chat_graph import ChatGraphError


def answer():
    return {
        "answer": "Your current CGPA is in your academic record.",
        "intent": "cgpa",
        "key_points": [],
        "actions": [],
        "follow_up_questions": [],
        "sources": [{"title": "Academic record"}],
        "confidence": "high",
        "escalate_to_human": False,
    }


class OpenRouterResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": json.dumps(answer())}}]}


class InvalidOllamaResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"message": {"content": "{}"}}


def test_ollama_is_used_as_primary_provider(monkeypatch):
    settings = type("Settings", (), {
        "ollama_model": "local-model",
        "ollama_url": "http://localhost:11434",
        "openrouter_api_key": SecretStr("test-key"),
        "openrouter_model": "mistralai/mistral-small-3.2-24b-instruct",
    })()
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings)
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        if "localhost" in url:
            return type("OllamaResponse", (), {
                "raise_for_status": lambda self: None,
                "json": lambda self: {"message": {"content": json.dumps(answer())}},
            })()
        pytest.fail("A valid Ollama response should not call OpenRouter.")

    monkeypatch.setattr(chat_graph_module.httpx, "post", post)

    result = chat_graph_module._generate_with_ollama({
        "question": "What is my CGPA?",
        "history": [],
        "context": {},
        "intent": "cgpa",
    })

    assert len(calls) == 1
    assert calls[0][0] == "http://localhost:11434/api/chat"
    assert calls[0][1]["json"]["model"] == "local-model"
    assert calls[0][1]["json"]["stream"] is False
    assert calls[0][1]["json"]["format"] == chat_graph_module.RESPONSE_SCHEMA
    assert "headers" not in calls[0][1]
    assert result["response"] == answer()
    assert result["model_provider"] == "ollama"
    assert result["model_name"] == "local-model"
    assert result["model_endpoint"] == "http://localhost:11434/api/chat"


def test_ollama_accepts_academic_intent(monkeypatch):
    settings = type("Settings", (), {
        "ollama_model": "local-model",
        "ollama_url": "http://localhost:11434",
        "openrouter_api_key": SecretStr(""),
        "openrouter_model": "unused",
    })()
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings)

    def post(_url, **kwargs):
        assert "academic" in kwargs["json"]["format"]["properties"]["intent"]["enum"]
        academic_answer = answer()
        academic_answer["intent"] = "academic"
        return type("Response", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {
                "message": {"content": json.dumps(academic_answer)}
            },
        })()

    monkeypatch.setattr(chat_graph_module.httpx, "post", post)

    result = chat_graph_module._generate_with_ollama({
        "question": "What does the grading document say?",
        "history": [],
        "context": {"academic_knowledge": {"documents": []}},
        "intent": "academic",
    })

    assert result["response"]["intent"] == "academic"


def test_ollama_unavailable_falls_back_to_openrouter(monkeypatch):
    settings = type("Settings", (), {
        "ollama_model": "local-model",
        "ollama_url": "http://localhost:11434",
        "openrouter_api_key": SecretStr("test-key"),
        "openrouter_model": "mistralai/mistral-small-3.2-24b-instruct",
    })()
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings)
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        if "localhost" in url:
            raise httpx.ConnectError("Ollama is offline.")
        return OpenRouterResponse()

    monkeypatch.setattr(chat_graph_module.httpx, "post", post)

    result = chat_graph_module._generate_with_ollama({
        "question": "What is my CGPA?",
        "history": [],
        "context": {"student": {"cgpa": 8.5}},
        "intent": "cgpa",
    })

    assert len(calls) == 2
    assert calls[1][0] == "https://openrouter.ai/api/v1/chat/completions"
    assert calls[1][1]["headers"] == {"Authorization": "Bearer test-key"}
    assert calls[1][1]["json"]["model"] == "mistralai/mistral-small-3.2-24b-instruct"
    assert calls[1][1]["json"]["messages"][-1] == {
        "role": "user",
        "content": "What is my CGPA?",
    }
    assert calls[1][1]["json"]["response_format"] == {"type": "json_object"}
    assert result["response"] == answer()
    assert result["model_provider"] == "openrouter"
    assert result["model_name"] == "mistralai/mistral-small-3.2-24b-instruct"
    assert result["model_endpoint"] == "https://openrouter.ai/api/v1/chat/completions"


def test_ollama_invalid_schema_falls_back_to_openrouter(monkeypatch):
    settings = type("Settings", (), {
        "ollama_model": "local-model",
        "ollama_url": "http://localhost:11434",
        "openrouter_api_key": SecretStr("test-key"),
        "openrouter_model": "mistralai/mistral-small-3.2-24b-instruct",
    })()
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings)
    calls = []

    def post(url, **_kwargs):
        calls.append(url)
        return InvalidOllamaResponse() if "localhost" in url else OpenRouterResponse()

    monkeypatch.setattr(chat_graph_module.httpx, "post", post)

    result = chat_graph_module._generate_with_ollama({
        "question": "What is my CGPA?",
        "history": [],
        "context": {},
        "intent": "cgpa",
    })

    assert len(calls) == 2
    assert result["response"] == answer()


def test_openrouter_is_used_directly_when_ollama_is_unset(monkeypatch):
    settings = type("Settings", (), {
        "ollama_model": "",
        "ollama_url": "http://localhost:11434",
        "openrouter_api_key": SecretStr("test-key"),
        "openrouter_model": "mistralai/mistral-small-3.2-24b-instruct",
    })()
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings)
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        return OpenRouterResponse()

    monkeypatch.setattr(chat_graph_module.httpx, "post", post)

    result = chat_graph_module._generate_with_ollama({
        "question": "What is my CGPA?",
        "history": [],
        "context": {},
        "intent": "cgpa",
    })

    assert calls == ["https://openrouter.ai/api/v1/chat/completions"]
    assert result["response"] == answer()


def test_openrouter_failure_is_reported(monkeypatch):
    settings = type("Settings", (), {
        "ollama_model": "",
        "openrouter_api_key": SecretStr("test-key"),
        "openrouter_model": "mistralai/mistral-small-3.2-24b-instruct",
    })()
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings)

    def unavailable(*_args, **_kwargs):
        raise httpx.ConnectError("unavailable")

    monkeypatch.setattr(
        chat_graph_module.httpx,
        "post",
        unavailable,
    )

    with pytest.raises(ChatGraphError, match="OpenRouter did not give a usable reply"):
        chat_graph_module._generate_with_ollama({
            "question": "What is my CGPA?",
            "history": [],
            "context": {},
            "intent": "cgpa",
        })


def test_ollama_failure_without_fallback_is_reported(monkeypatch):
    settings = type("Settings", (), {
        "ollama_model": "local-model",
        "ollama_url": "http://localhost:11434",
        "openrouter_api_key": SecretStr(""),
        "openrouter_model": "mistralai/mistral-small-3.2-24b-instruct",
    })()
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings)

    def unavailable(*_args, **_kwargs):
        raise httpx.ConnectError("Ollama is offline.")

    monkeypatch.setattr(chat_graph_module.httpx, "post", unavailable)

    with pytest.raises(ChatGraphError, match="language model did not give a usable reply"):
        chat_graph_module._generate_with_ollama({
            "question": "What is my CGPA?",
            "history": [],
            "context": {},
            "intent": "cgpa",
        })
