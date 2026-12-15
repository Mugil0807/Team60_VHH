"""Configuration and shared environment helpers (owner: Person 2)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    api_key: str
    base_url: str
    model: str


def store_today() -> date:
    """Return the fixed evaluation date from STORE_TODAY (never datetime.now())."""
    raw = os.environ.get("STORE_TODAY", "2026-12-16").strip()
    return date.fromisoformat(raw)


def refund_auto_limit() -> Decimal:
    """Return the auto-refund limit in INR as a Decimal."""
    raw = os.environ.get("REFUND_AUTO_LIMIT", "5000").strip()
    return Decimal(raw)


def llm_offline() -> bool:
    """When True, LLM calls must only read from the local cache."""
    return os.environ.get("LLM_OFFLINE", "0").strip() == "1"


def llm_cache_dir() -> Path:
    """Directory holding the deterministic LLM JSONL cache."""
    raw = os.environ.get("LLM_CACHE_DIR", "eval/llm_cache").strip()
    return Path(raw)


def policy_rules_path() -> Path:
    """Path to machine-readable policy rules YAML."""
    return Path(__file__).resolve().parent.parent / "policy" / "rules.yaml"


def provider_configs() -> list[ProviderConfig]:
    """Build ordered LLM provider configs from LLM_PROVIDERS."""
    names = [
        p.strip().lower()
        for p in os.environ.get("LLM_PROVIDERS", "nvidia,groq").split(",")
        if p.strip()
    ]
    defaults = {
        "nvidia": (
            "https://integrate.api.nvidia.com/v1",
            "nvidia/nemotron-3.5-lightning-30b-a3b",
        ),
        "groq": (
            "https://api.groq.com/openai/v1",
            "llama-3.3-70b-versatile",
        ),
    }
    configs: list[ProviderConfig] = []
    for name in names:
        prefix = name.upper()
        default_url, default_model = defaults.get(name, ("", ""))
        api_key = os.environ.get(f"{prefix}_API_KEY", "").strip()
        base_url = os.environ.get(f"{prefix}_BASE_URL", default_url).strip() or default_url
        model = os.environ.get(f"{prefix}_MODEL", default_model).strip() or default_model
        configs.append(
            ProviderConfig(
                name=name,
                api_key=api_key,
                base_url=base_url,
                model=model,
            )
        )
    return configs
