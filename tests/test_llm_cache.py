"""Tests for LLM offline cache behaviour (owner: Person 2)."""

from __future__ import annotations

import json

import pytest
from pydantic import BaseModel

from app.llm import client


class _DummySchema(BaseModel):
    ok: bool


def test_offline_cache_hit_and_miss(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_OFFLINE", "1")
    client.clear_cache_memory()

    key = client.cache_key("test", "sys", "usr", "_DummySchema")
    (tmp_path / "cache.jsonl").write_text(
        json.dumps({"key": key, "purpose": "test", "provider": "nvidia", "model": "m", "response": '{"ok": true}'})
        + "\n",
        encoding="utf-8",
    )

    res = client.complete_json("sys", "usr", _DummySchema, purpose="test")
    assert res.ok is True
    meta = client.last_call_meta()
    assert meta is not None and meta.cache_hit is True

    with pytest.raises(client.LLMUnavailableError):
        client.complete_json("sys", "different", _DummySchema, purpose="test")
