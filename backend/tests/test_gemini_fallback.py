import json

import httpx
import pytest
from pydantic import SecretStr

from app.config import cloud_providers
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


STATE = {"question": "What is my CGPA?", "history": [{"role": "assistant", "content": "Hi"}],
         "context": {}, "intent": "cgpa"}


def settings(**overrides):
    values = {
        "ollama_model": "",
        "ollama_url": "http://localhost:11434",
        "openrouter_api_key": SecretStr("or-key"),
        "openrouter_model": "free/model:free",
        "openrouter_fallback_models": "",
        "gemini_api_key": SecretStr("gm-key"),
        "gemini_model": "gemini-a",
        "gemini_fallback_models": "gemini-b",
        "llm_provider_order": "openrouter,gemini",
        "llm_attempt_budget_seconds": 60,
    }
    values.update(overrides)
    return type("Settings", (), values)()


class Response:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://example.test")
            raise httpx.HTTPStatusError("error", request=request,
                                        response=httpx.Response(self.status_code, request=request))

    def json(self):
        return self._body


def gemini_body(text, model="gemini-a-001"):
    return {"candidates": [{"content": {"parts": [
        {"text": "thinking...", "thought": True}, {"text": text}]}}], "modelVersion": model}


def openrouter_body():
    return {"choices": [{"message": {"content": json.dumps(answer())}}], "model": "free/model:free"}


def test_provider_order_skips_providers_without_a_key():
    assert cloud_providers(settings()) == ["openrouter", "gemini"]
    assert cloud_providers(settings(llm_provider_order="gemini,openrouter")) == ["gemini", "openrouter"]
    assert cloud_providers(settings(gemini_api_key=SecretStr(""))) == ["openrouter"]
    # A keyed provider missing from the order is still tried last.
    assert cloud_providers(settings(llm_provider_order="gemini")) == ["gemini", "openrouter"]


def test_openrouter_failure_falls_back_to_gemini(monkeypatch):
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings())
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        if "openrouter" in url:
            return Response(429, {})
        return Response(200, gemini_body(json.dumps(answer())))

    monkeypatch.setattr(chat_graph_module.httpx, "post", post)
    result = chat_graph_module._generate_with_ollama(STATE)

    assert [url.split("/")[2] for url, _ in calls] == [
        "openrouter.ai", "generativelanguage.googleapis.com"]
    gemini_call = calls[1][1]
    assert gemini_call["headers"] == {"x-goog-api-key": "gm-key"}
    assert gemini_call["json"]["generationConfig"]["responseMimeType"] == "application/json"
    assert [c["role"] for c in gemini_call["json"]["contents"]] == ["model", "user"]
    assert "Disha" in gemini_call["json"]["systemInstruction"]["parts"][0]["text"]
    assert result["response"] == answer()
    assert result["model_provider"] == "gemini"
    assert result["model_name"] == "gemini-a-001"


def test_gemini_first_locally_then_its_fallback_model(monkeypatch):
    monkeypatch.setattr(chat_graph_module, "get_settings",
                        lambda: settings(llm_provider_order="gemini,openrouter"))
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        if "gemini-a" in url:
            return Response(503, {})
        return Response(200, gemini_body("```json\n" + json.dumps(answer()) + "\n```", "gemini-b"))

    monkeypatch.setattr(chat_graph_module.httpx, "post", post)
    result = chat_graph_module._generate_with_ollama(STATE)

    assert len(calls) == 2 and "gemini-b" in calls[1]
    assert result["model_provider"] == "gemini"
    assert result["model_name"] == "gemini-b"


def test_gemini_failure_falls_back_to_openrouter(monkeypatch):
    monkeypatch.setattr(chat_graph_module, "get_settings",
                        lambda: settings(llm_provider_order="gemini,openrouter"))
    monkeypatch.setattr(chat_graph_module.httpx, "post", lambda url, **kwargs: (
        Response(200, gemini_body("not json")) if "googleapis" in url else Response(200, openrouter_body())))

    result = chat_graph_module._generate_with_ollama(STATE)

    assert result["model_provider"] == "openrouter"


def test_all_providers_failing_raises(monkeypatch):
    monkeypatch.setattr(chat_graph_module, "get_settings", lambda: settings())
    monkeypatch.setattr(chat_graph_module.httpx, "post", lambda url, **kwargs: Response(429, {}))

    with pytest.raises(ChatGraphError):
        chat_graph_module._generate_with_ollama(STATE)
