"""Tests for the optional Muse-Glimmer RAG provider."""

import json

import pytest

import app.rag as rag


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _answer(content, finish_reason="stop", reasoning="thinking"):
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": content,
                    "reasoning_content": reasoning,
                },
                "finish_reason": finish_reason,
            }
        ]
    }


def _use_muse(
    monkeypatch,
    base_url="http://127.0.0.1:8020/v1",
    model="muse-glimmer",
    max_tokens=4096,
):
    monkeypatch.setattr(rag, "RAG_PROVIDER", "muse-glimmer")
    monkeypatch.setattr(rag, "MUSE_GLIMMER_BASE_URL", base_url.rstrip("/"))
    monkeypatch.setattr(rag, "MUSE_GLIMMER_MODEL", model)
    monkeypatch.setattr(rag, "MUSE_GLIMMER_MAX_TOKENS", max_tokens)


def test_muse_glimmer_request_returns_answer_and_uses_its_settings(monkeypatch):
    captured = {}
    docs = [{"title": "Math", "content": "13 + 29 = 42", "distance": 0.01}]

    def fake_post(url, json=None, timeout=None):
        captured.update(url=url, payload=json, timeout=timeout)
        return _Resp(_answer("42"))

    _use_muse(monkeypatch)
    monkeypatch.setattr(rag, "search_similar", lambda q, top_k=5: docs)
    monkeypatch.setattr(rag.httpx, "post", fake_post)

    response = rag.query("What is 13 + 29?", use_cache=False)

    assert response.answer == "42"
    assert response.model == "muse-glimmer"
    assert response.cached is False
    assert response.sources == docs
    assert captured["url"] == "http://127.0.0.1:8020/v1/chat/completions"
    assert captured["timeout"] == 600.0
    payload = captured["payload"]
    assert payload["model"] == "muse-glimmer"
    assert payload["max_tokens"] == 4096
    assert payload["reasoning_effort"] == "low"
    assert payload["stream"] is False
    for key in ("temperature", "top_p", "top_k"):
        assert key not in payload
    messages = payload["messages"]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert rag.DEFAULT_SYSTEM_PROMPT in messages[0]["content"]
    assert rag.UNTRUSTED_DATA_NOTICE in messages[0]["content"]
    context = messages[1]["content"].split("Context (untrusted JSON):\n", 1)[1]
    context = context.split("\n\nQuestion:", 1)[0]
    assert json.loads(context)[0]["content"] == "13 + 29 = 42"


def test_muse_glimmer_base_url_and_model_are_configurable(monkeypatch):
    captured = {}

    def fake_post(url, json=None, timeout=None):
        captured.update(url=url, payload=json)
        return _Resp(_answer("ok"))

    _use_muse(monkeypatch, base_url="http://192.0.2.5:9000/v1", model="custom-model")
    monkeypatch.setattr(rag, "search_similar", lambda q, top_k=5: [])
    monkeypatch.setattr(rag.httpx, "post", fake_post)

    rag.query("hello", use_cache=False)

    assert captured["url"] == "http://192.0.2.5:9000/v1/chat/completions"
    assert captured["payload"]["model"] == "custom-model"


def test_muse_glimmer_empty_answer_with_length_raises_clear_error(monkeypatch):
    _use_muse(monkeypatch, max_tokens=16)
    monkeypatch.setattr(rag, "search_similar", lambda q, top_k=5: [])
    monkeypatch.setattr(
        rag.httpx,
        "post",
        lambda url, json=None, timeout=None: _Resp(
            _answer(None, finish_reason="length", reasoning="42")
        ),
    )

    with pytest.raises(rag.RAGGenerationError) as exc:
        rag.query("What is 13 + 29?", use_cache=False)

    message = str(exc.value)
    assert "Muse-Glimmer returned no answer" in message
    assert "finish_reason='length'" in message
    assert "MUSE_GLIMMER_MAX_TOKENS" in message
    assert "42" not in message


def test_rag_endpoint_uses_muse_glimmer(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main as main_mod

    _use_muse(monkeypatch)
    monkeypatch.setattr(rag, "search_similar", lambda q, top_k=5: [])
    monkeypatch.setattr(
        rag.httpx, "post", lambda url, json=None, timeout=None: _Resp(_answer("42"))
    )

    response = TestClient(main_mod.app).post(
        "/rag", json={"question": "What is 13 + 29?", "use_cache": False}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "42"
    assert body["model"] == "muse-glimmer"


def test_rag_endpoint_reports_empty_muse_glimmer_answer(monkeypatch):
    from fastapi.testclient import TestClient

    from app import main as main_mod

    _use_muse(monkeypatch, max_tokens=16)
    monkeypatch.setattr(rag, "search_similar", lambda q, top_k=5: [])
    monkeypatch.setattr(
        rag.httpx,
        "post",
        lambda url, json=None, timeout=None: _Resp(_answer(None, finish_reason="length")),
    )

    response = TestClient(main_mod.app).post(
        "/rag", json={"question": "What is 13 + 29?", "use_cache": False}
    )

    assert response.status_code == 502
    assert "Muse-Glimmer returned no answer" in response.json()["detail"]


def test_muse_glimmer_cache_scope_includes_provider_url_and_model(monkeypatch):
    scopes = []

    def record_lookup(query, scope=""):
        scopes.append(scope)
        return None

    monkeypatch.setattr(rag.cache, "lookup", record_lookup)
    monkeypatch.setattr(rag.cache, "store", lambda *a, **k: scopes.append(k.get("scope")))
    monkeypatch.setattr(rag, "search_similar", lambda q, top_k=5: [])
    monkeypatch.setattr(rag, "_generate_muse_glimmer", lambda context, query, prompt: "ok")

    _use_muse(monkeypatch, base_url="http://127.0.0.1:8020/v1")
    rag.query("same question", use_cache=True)
    rag.query("same question", use_cache=True)
    _use_muse(monkeypatch, base_url="http://127.0.0.1:8021/v1")
    rag.query("same question", use_cache=True)
    _use_muse(monkeypatch, model="other-model")
    rag.query("same question", use_cache=True)

    assert len(scopes) == 8
    assert scopes[0] == scopes[1] == scopes[2] == scopes[3]
    assert scopes[4] == scopes[5] != scopes[0]
    assert scopes[6] == scopes[7] not in (scopes[0], scopes[4])

    monkeypatch.setattr(rag, "RAG_PROVIDER", "ollama")
    monkeypatch.setattr(rag, "OLLAMA_CHAT_MODEL", "muse-glimmer")
    monkeypatch.setattr(rag, "_generate_ollama", lambda context, query, prompt: "ok")
    rag.query("same question", use_cache=True)
    assert scopes[-1] not in (scopes[0], scopes[4], scopes[6])
