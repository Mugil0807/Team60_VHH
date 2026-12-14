import uuid
from unittest.mock import patch

import httpx
import pytest
from app.interpret import ProviderError
from app.store import connect, make_session
from app.workflow import resolve


def test_provider_failure_creates_no_action(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "fixture")
    url = "https://integrate.api.nvidia.com/v1/chat/completions"
    with connect() as db, db.transaction(force_rollback=True):
        session = make_session(db, 1042, {})
        with patch(
            "app.interpret.httpx.post",
            return_value=httpx.Response(429, request=httpx.Request("POST", url)),
        ):
            with pytest.raises(ProviderError):
                resolve(db, session, uuid.uuid4(), "Refund 1042", "nvidia")
        assert not db.execute(
            "SELECT id FROM cases WHERE session_id=%s", (session,)
        ).fetchone()
        assert not db.execute(
            """SELECT f.id FROM sessions s JOIN orders o ON o.customer_id=s.customer_id
             JOIN order_items i ON i.order_id=o.id JOIN refunds f ON f.item_id=i.id WHERE s.token=%s""",
            (session,),
        ).fetchone()


def test_partial_then_second_request_requires_review():
    with connect() as db, db.transaction(force_rollback=True):
        session = make_session(db, 1042, {"qty": 2, "paid": 79901})
        first = resolve(
            db, session, uuid.uuid4(), "Refund one unit on 1042", "baseline"
        )
        second = resolve(db, session, uuid.uuid4(), "Refund 1042", "baseline")
        assert (first["amount_paise"], second["action"]) == (39950, "escalate")
        assert (
            db.execute(
                "SELECT review_status FROM escalations WHERE case_id=%s",
                (second["case_id"],),
            ).fetchone()["review_status"]
            == "open"
        )
