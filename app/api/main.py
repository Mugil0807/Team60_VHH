"""HTTP API for the support agent (owner: Person 3).

    uvicorn app.api.main:app

POST /v1/conversations/{conversation_id}/messages  -> handle_turn (Person 2)
GET  /v1/conversations/{conversation_id}/audit     -> agent_actions rows (Person 1's table)
GET  /health                                       -> {status, db}
GET  /version                                      -> {commit_sha, model_version, policy_version, llm_model}

The agent and database are imported lazily, so the API starts (and /health and
/version answer) even when they are not available yet.
"""

from __future__ import annotations

import importlib
import logging
import os
import subprocess
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

log = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[2]

CONVERSATION_ID = r"^[A-Za-z0-9_-]{1,64}$"
CUSTOMER_ID = r"^C[0-9]{7}$"
MAX_MESSAGE_CHARS = 2000

app = FastAPI(
    title="Track C support agent",
    version=os.getenv("MODEL_VERSION", "hybrid-v1"),
    description="Customer support resolution agent: refunds, returns, late deliveries, address changes.",
)


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str = Field(pattern=CUSTOMER_ID, examples=["C9000001"])
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS,
                         examples=["I want to return the shirt from my last order"])

    @field_validator("message")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message must not be blank")
        return v


class TurnOut(BaseModel):
    reply: str
    decision: dict[str, Any]
    tool_calls: list[dict[str, Any]]


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    db: Literal["ok", "fail"]


class VersionOut(BaseModel):
    commit_sha: str
    model_version: str
    policy_version: str
    llm_model: str


def _import(module: str, attr: str) -> Callable[..., Any] | None:
    try:
        fn = getattr(importlib.import_module(module), attr, None)
    except Exception as exc:  # noqa: BLE001 - a missing or broken module means "not available"
        log.warning("%s.%s unavailable: %s", module, attr, exc)
        return None
    return fn if callable(fn) else None


def get_handle_turn() -> Callable[..., Any] | None:
    return _import("app.agent.orchestrator", "handle_turn")


def get_ping() -> Callable[[], bool] | None:
    return _import("app.db", "ping")


def get_fetch_all() -> Callable[..., list[dict]] | None:
    return _import("app.db", "fetch_all")


def _plain(value: Any) -> Any:
    """JSON-safe without turning money into floats."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


@app.post("/v1/conversations/{conversation_id}/messages", response_model=TurnOut)
def post_message(
    body: MessageIn,
    conversation_id: str = PathParam(pattern=CONVERSATION_ID),
    mode: Literal["hybrid", "baseline"] = Query("hybrid"),
    handle_turn: Callable[..., Any] | None = Depends(get_handle_turn),
) -> TurnOut:
    if handle_turn is None:
        raise HTTPException(503, "agent is not available")
    try:
        result = handle_turn(conversation_id, body.customer_id, body.message, mode=mode)
    except Exception:  # noqa: BLE001
        log.exception("handle_turn failed for conversation %s", conversation_id)
        raise HTTPException(500, "the agent could not complete this turn; nothing further was changed") from None
    if not isinstance(result, dict) or not {"reply", "decision", "tool_calls"} <= set(result):
        log.error("handle_turn returned an unexpected shape: %r", type(result))
        raise HTTPException(500, "the agent returned an invalid response")
    return TurnOut(**_plain(result))


_AUDIT_SQL = """
SELECT action_id, turn, tool_name, args, result, status, decision, rule_ids, created_at
FROM agent_actions
WHERE conversation_id = %s
ORDER BY action_id
"""


@app.get("/v1/conversations/{conversation_id}/audit")
def get_audit(
    conversation_id: str = PathParam(pattern=CONVERSATION_ID),
    fetch_all: Callable[..., list[dict]] | None = Depends(get_fetch_all),
) -> list[dict[str, Any]]:
    if fetch_all is None:
        raise HTTPException(503, "database is not available")
    try:
        rows = fetch_all(_AUDIT_SQL, (conversation_id,))
    except Exception:  # noqa: BLE001
        log.exception("audit query failed")
        raise HTTPException(503, "database is not available") from None
    if not rows:
        raise HTTPException(404, "no audit entries for this conversation")
    return _plain(rows)


@app.get("/health", response_model=HealthOut)
def health(ping: Callable[[], bool] | None = Depends(get_ping)) -> HealthOut:
    ok = False
    if ping is not None:
        try:
            ok = bool(ping())
        except Exception:  # noqa: BLE001 - health must never raise
            ok = False
    return HealthOut(status="ok" if ok else "degraded", db="ok" if ok else "fail")


def commit_sha() -> str:
    if os.getenv("GIT_SHA"):
        return os.environ["GIT_SHA"]
    if os.getenv("RENDER_GIT_COMMIT"):
        return os.environ["RENDER_GIT_COMMIT"][:7]
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT,
                             capture_output=True, text=True, timeout=5, check=True)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def llm_model() -> str:
    providers = [p.strip() for p in os.getenv("LLM_PROVIDERS", "").split(",") if p.strip()]
    if not providers:
        return "unset"
    return os.getenv(f"{providers[0].upper()}_MODEL") or f"{providers[0]} (model unset)"


STATIC_DIR = Path(__file__).resolve().parent / "static"
if (STATIC_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(STATIC_DIR / "assets")), name="assets")


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def ui_home():
    index_path = STATIC_DIR / "index.html"
    if index_path.is_file():
        return FileResponse(index_path)
    ui_path = Path(__file__).resolve().parent / "ui.html"
    return HTMLResponse(ui_path.read_text(encoding="utf-8"))


_SAMPLE_CUSTOMERS_SQL = """
SELECT c.customer_id, c.tier, c.region,
       o.order_id, o.total_paid, s.status AS shipment_status
FROM customers c
LEFT JOIN LATERAL (
    SELECT order_id, total_paid
    FROM orders
    WHERE customer_id = c.customer_id
    ORDER BY created_at DESC
    LIMIT 1
) o ON true
LEFT JOIN shipments s ON s.order_id = o.order_id
WHERE c.customer_id !~ '^C9'
ORDER BY c.customer_id
LIMIT 8
"""


@app.get("/v1/customers/sample")
def sample_customers(
    fetch_all: Callable[..., list[dict]] | None = Depends(get_fetch_all),
) -> list[dict[str, Any]]:
    if fetch_all is None:
        return []
    try:
        return _plain(fetch_all(_SAMPLE_CUSTOMERS_SQL))
    except Exception:  # noqa: BLE001
        return []


_CUSTOMER_ORDERS_SQL = """
SELECT o.order_id, o.created_at, o.total_paid,
       s.status AS shipment_status, s.promised_by, s.delivered_at,
       COALESCE(
         (SELECT json_agg(json_build_object(
            'order_item_id', oi.order_item_id,
            'name', oi.name,
            'category', oi.category,
            'unit_price', oi.unit_price,
            'qty', oi.qty,
            'refunded_amount', oi.refunded_amount,
            'in_stock', oi.in_stock,
            'is_opened', oi.is_opened
          ) ORDER BY oi.order_item_id)
          FROM order_items oi WHERE oi.order_id = o.order_id),
         '[]'::json
       ) AS items
FROM orders o
LEFT JOIN shipments s ON s.order_id = o.order_id
WHERE o.customer_id = %s
ORDER BY o.created_at DESC
LIMIT 6
"""


@app.get("/v1/customers/{customer_id}/orders")
def customer_orders(
    customer_id: str = PathParam(pattern=CUSTOMER_ID),
    fetch_all: Callable[..., list[dict]] | None = Depends(get_fetch_all),
) -> list[dict[str, Any]]:
    if fetch_all is None:
        raise HTTPException(503, "database is not available")
    try:
        return _plain(fetch_all(_CUSTOMER_ORDERS_SQL, (customer_id,)))
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "database is not available") from None


@app.get("/version", response_model=VersionOut)
def version() -> VersionOut:
    return VersionOut(
        commit_sha=commit_sha(),
        model_version=os.getenv("MODEL_VERSION", "unset"),
        policy_version=os.getenv("POLICY_VERSION", "unset"),
        llm_model=llm_model(),
    )
