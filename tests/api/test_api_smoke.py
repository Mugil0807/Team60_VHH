"""API smoke tests. The agent and database are replaced with fakes through dependency overrides."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api import main
from app.api.main import app

URL = "/v1/conversations/conv-1/messages"


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def fake_agent(calls):
    def handle_turn(conversation_id, customer_id, message, mode="hybrid"):
        calls.append((conversation_id, customer_id, message, mode))
        return {
            "reply": "Your refund of Rs 1499.00 has been issued.",
            "decision": {"action": "REFUND", "amount": Decimal("1499.00"), "escalate": False, "rule_ids": ["R1"]},
            "tool_calls": [{"tool": "issue_refund", "amount": Decimal("1499.00")}],
        }
    return handle_turn


def test_health_ok_and_degraded(client):
    app.dependency_overrides[main.get_ping] = lambda: (lambda: True)
    assert client.get("/health").json() == {"status": "ok", "db": "ok"}

    def boom():
        raise ConnectionError("down")

    app.dependency_overrides[main.get_ping] = lambda: boom
    assert client.get("/health").json() == {"status": "degraded", "db": "fail"}
    app.dependency_overrides[main.get_ping] = lambda: None
    assert client.get("/health").status_code == 200


def test_version_reads_environment(client, monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc1234")
    monkeypatch.setenv("MODEL_VERSION", "hybrid-v1")
    monkeypatch.setenv("POLICY_VERSION", "v1")
    monkeypatch.setenv("LLM_PROVIDERS", "nvidia,groq")
    monkeypatch.setenv("NVIDIA_MODEL", "meta/llama-3.1-70b-instruct")
    assert client.get("/version").json() == {
        "commit_sha": "abc1234", "model_version": "hybrid-v1",
        "policy_version": "v1", "llm_model": "meta/llama-3.1-70b-instruct",
    }


def test_full_conversation_turn(client):
    calls = []
    app.dependency_overrides[main.get_handle_turn] = lambda: fake_agent(calls)
    r = client.post(URL, json={"customer_id": "C9000001", "message": "refund my shirt"})
    assert r.status_code == 200
    body = r.json()
    assert body["decision"]["amount"] == "1499.00"  # money stays a string, never a float
    assert body["tool_calls"][0]["tool"] == "issue_refund"
    assert calls == [("conv-1", "C9000001", "refund my shirt", "hybrid")]

    client.post(URL + "?mode=baseline", json={"customer_id": "C9000001", "message": "again"})
    assert calls[-1][3] == "baseline"


@pytest.mark.parametrize("body", [
    {"customer_id": "C9000001", "message": ""},
    {"customer_id": "C9000001", "message": "   "},
    {"customer_id": "C9000001", "message": "x" * 2001},
    {"customer_id": "9000001", "message": "hi"},
    {"customer_id": "C9000001"},
    {"customer_id": "C9000001", "message": "hi", "extra": 1},
])
def test_invalid_input_is_422(client, body):
    app.dependency_overrides[main.get_handle_turn] = lambda: fake_agent([])
    assert client.post(URL, json=body).status_code == 422


def test_invalid_conversation_id_is_422(client):
    app.dependency_overrides[main.get_handle_turn] = lambda: fake_agent([])
    r = client.post("/v1/conversations/bad%20id!/messages", json={"customer_id": "C9000001", "message": "hi"})
    assert r.status_code == 422


def test_agent_unavailable_is_503(client):
    app.dependency_overrides[main.get_handle_turn] = lambda: None
    r = client.post(URL, json={"customer_id": "C9000001", "message": "hi"})
    assert r.status_code == 503 and r.json()["detail"] == "agent is not available"


def test_agent_crash_is_clean_500(client):
    def crash(*a, **k):
        raise RuntimeError("secret internals")

    app.dependency_overrides[main.get_handle_turn] = lambda: crash
    r = client.post(URL, json={"customer_id": "C9000001", "message": "hi"})
    assert r.status_code == 500 and "secret" not in r.text


def test_audit_rows(client):
    seen = []

    def fetch_all(sql, params):
        seen.append(params)
        return [{"action_id": 1, "turn": 1, "tool_name": "issue_refund", "args": {"amount": "1499.00"},
                 "result": {"ok": True}, "status": "ok", "decision": None, "rule_ids": ["R1"],
                 "created_at": datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)}]

    app.dependency_overrides[main.get_fetch_all] = lambda: fetch_all
    r = client.get("/v1/conversations/conv-1/audit")
    assert r.status_code == 200
    assert r.json()[0]["created_at"].startswith("2026-12-16T10:00")
    assert seen == [("conv-1",)]

    app.dependency_overrides[main.get_fetch_all] = lambda: (lambda sql, params: [])
    assert client.get("/v1/conversations/unknown/audit").status_code == 404


def test_openapi_docs_available(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/health", "/version", "/v1/conversations/{conversation_id}/messages",
            "/v1/conversations/{conversation_id}/audit"} <= set(paths)
