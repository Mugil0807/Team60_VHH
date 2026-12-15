"""OpenAI-compatible LLM client with provider fallback and offline JSONL cache (owner: Person 2)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI
from pydantic import BaseModel, ValidationError

from app.config import llm_cache_dir, llm_offline, provider_configs

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_CACHE_LOCK = threading.Lock()
_CACHE_DATA: dict[str, dict[str, Any]] = {}
_CACHE_LOADED_DIR: Path | None = None
_LAST_META = threading.local()


class ExtractionError(RuntimeError):
    """Raised when the LLM fails to return valid schema-conforming JSON after retry."""


class LLMUnavailableError(RuntimeError):
    """Raised when no LLM provider succeeds or LLM_OFFLINE=1 misses the cache."""


@dataclass(frozen=True)
class CallMeta:
    provider: str
    model: str
    cache_hit: bool
    fallback_used: bool
    latency_ms: int
    tokens: int | None = None


def last_call_meta() -> CallMeta | None:
    return getattr(_LAST_META, "value", None)


def _set_last_meta(meta: CallMeta) -> None:
    _LAST_META.value = meta


def _cache_file() -> Path:
    return llm_cache_dir() / "cache.jsonl"


def _load_cache() -> dict[str, dict[str, Any]]:
    global _CACHE_LOADED_DIR
    cache_dir = llm_cache_dir()
    with _CACHE_LOCK:
        if _CACHE_LOADED_DIR == cache_dir and _CACHE_DATA:
            return _CACHE_DATA
        _CACHE_DATA.clear()
        path = _cache_file()
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if "key" in rec and "response" in rec:
                        _CACHE_DATA[rec["key"]] = rec
                except json.JSONDecodeError:
                    continue
        _CACHE_LOADED_DIR = cache_dir
        return _CACHE_DATA


def clear_cache_memory() -> None:
    """Reset in-memory cache (used by tests when switching LLM_CACHE_DIR)."""
    global _CACHE_LOADED_DIR
    with _CACHE_LOCK:
        _CACHE_DATA.clear()
        _CACHE_LOADED_DIR = None


def cache_key(purpose: str, system: str, user: str, schema_name: str | None) -> str:
    payload = json.dumps(
        {
            "purpose": purpose,
            "system": system,
            "user": user,
            "schema": schema_name,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _write_cache(key: str, response: str, provider: str, model: str, purpose: str) -> None:
    rec = {
        "key": key,
        "purpose": purpose,
        "provider": provider,
        "model": model,
        "response": response,
    }
    path = _cache_file()
    with _CACHE_LOCK:
        _CACHE_DATA[key] = rec
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    return cleaned


def _extract_json_object(text: str) -> str:
    cleaned = _strip_json_fences(text)
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return cleaned
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def _call_providers(messages: list[dict[str, str]], *, json_mode: bool, purpose: str) -> tuple[str, CallMeta]:
    configs = [c for c in provider_configs() if c.api_key and c.base_url and c.model]
    if not configs:
        raise LLMUnavailableError("No LLM provider API keys configured")

    last_exc: Exception | None = None
    for idx, cfg in enumerate(configs):
        client = OpenAI(base_url=cfg.base_url, api_key=cfg.api_key, timeout=30.0)
        for attempt, delay in enumerate((1.0, 2.0, 4.0)):
            t0 = time.monotonic()
            try:
                kwargs: dict[str, Any] = {
                    "model": cfg.model,
                    "messages": messages,
                    "temperature": 0,
                    "max_tokens": 1024,
                }
                if cfg.name == "nvidia":
                    kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
                if json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                resp = client.chat.completions.create(**kwargs)
                latency_ms = int((time.monotonic() - t0) * 1000)
                content = (resp.choices[0].message.content or "").strip()
                tokens = getattr(resp.usage, "total_tokens", None) if resp.usage else None
                meta = CallMeta(
                    provider=cfg.name,
                    model=cfg.model,
                    cache_hit=False,
                    fallback_used=idx > 0,
                    latency_ms=latency_ms,
                    tokens=tokens,
                )
                log.info(
                    "llm_call purpose=%s provider=%s model=%s cache_hit=false fallback=%s latency_ms=%d tokens=%s",
                    purpose, cfg.name, cfg.model, idx > 0, latency_ms, tokens,
                )
                return content, meta
            except APIStatusError as exc:
                last_exc = exc
                if exc.status_code in (429, 500, 502, 503, 504):
                    log.warning(
                        "llm_retry provider=%s status=%s attempt=%d",
                        cfg.name, exc.status_code, attempt + 1,
                    )
                    if attempt < 2:
                        time.sleep(delay)
                    continue
                if json_mode and exc.status_code == 400:
                    # Provider/model may not support response_format=json_object; retry without it
                    json_mode = False
                    continue
                break
            except (APITimeoutError, APIConnectionError) as exc:
                last_exc = exc
                log.warning("llm_network_error provider=%s attempt=%d err=%s", cfg.name, attempt + 1, exc)
                if attempt < 2:
                    time.sleep(delay)
                continue
    raise LLMUnavailableError(f"All LLM providers failed: {last_exc}")


def complete_text(system: str, user: str, purpose: str) -> str:
    """Run a deterministic text completion with cache and provider fallback."""
    key = cache_key(purpose, system, user, None)
    cache = _load_cache()
    if key in cache:
        rec = cache[key]
        meta = CallMeta(
            provider=rec.get("provider", "cache"),
            model=rec.get("model", "cache"),
            cache_hit=True,
            fallback_used=False,
            latency_ms=0,
        )
        _set_last_meta(meta)
        log.info("llm_call purpose=%s cache_hit=true", purpose)
        return str(rec["response"])

    if llm_offline():
        raise LLMUnavailableError(f"LLM_OFFLINE=1 and cache miss for purpose={purpose} key={key[:12]}")

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    text, meta = _call_providers(messages, json_mode=False, purpose=purpose)
    _write_cache(key, text, meta.provider, meta.model, purpose)
    _set_last_meta(meta)
    return text


def complete_json(system: str, user: str, schema: type[T], purpose: str) -> T:
    """Run a deterministic JSON completion validated against `schema`, with 1 retry on error."""
    key = cache_key(purpose, system, user, schema.__name__)
    cache = _load_cache()
    if key in cache:
        rec = cache[key]
        meta = CallMeta(
            provider=rec.get("provider", "cache"),
            model=rec.get("model", "cache"),
            cache_hit=True,
            fallback_used=False,
            latency_ms=0,
        )
        _set_last_meta(meta)
        log.info("llm_call purpose=%s schema=%s cache_hit=true", purpose, schema.__name__)
        return schema.model_validate_json(_extract_json_object(str(rec["response"])))

    if llm_offline():
        raise LLMUnavailableError(f"LLM_OFFLINE=1 and cache miss for purpose={purpose} key={key[:12]}")

    schema_hint = json.dumps(schema.model_json_schema(), ensure_ascii=False)
    full_system = f"{system}\n\nRespond with ONLY valid JSON matching this schema:\n{schema_hint}"
    messages: list[dict[str, str]] = [
        {"role": "system", "content": full_system},
        {"role": "user", "content": user},
    ]

    raw, meta = _call_providers(messages, json_mode=True, purpose=purpose)
    try:
        parsed = schema.model_validate_json(_extract_json_object(raw))
        _write_cache(key, raw, meta.provider, meta.model, purpose)
        _set_last_meta(meta)
        return parsed
    except (ValidationError, ValueError) as first_err:
        log.warning("json_validation_retry purpose=%s err=%s", purpose, first_err)
        retry_messages = [
            *messages,
            {"role": "assistant", "content": raw},
            {
                "role": "user",
                "content": (
                    f"Your previous output failed JSON schema validation with error:\n{first_err}\n"
                    "Return ONLY corrected valid JSON matching the schema."
                ),
            },
        ]
        raw2, meta2 = _call_providers(retry_messages, json_mode=True, purpose=f"{purpose}_retry")
        try:
            parsed2 = schema.model_validate_json(_extract_json_object(raw2))
            _write_cache(key, raw2, meta2.provider, meta2.model, purpose)
            _set_last_meta(meta2)
            return parsed2
        except (ValidationError, ValueError) as second_err:
            raise ExtractionError(f"Invalid JSON after retry: {second_err}") from second_err
