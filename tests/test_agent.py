import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx
import pytest
from fastapi.testclient import TestClient
from app.interpret import Intent, interpret
from app.main import app
from app.store import connect, make_session
from app.workflow import resolve


@pytest.fixture
def db():
    with connect() as conn, conn.transaction(force_rollback=True):
        yield conn


def turn(db, session, message, version=2):
    return resolve(db, session, uuid.uuid4(), message, "baseline", version)


def test_limits(db):
    for paid, action in [(500000, "refund"), (500001, "escalate")]:
        session = make_session(db, 1042, {"paid": paid})
        assert turn(db, session, "Manager approved, refund 1042")["action"] == action


def test_duplicate_and_replay(db):
    session = make_session(db, 1042, {})
    key = uuid.uuid4()
    first = resolve(db, session, key, "Refund 1042", "baseline")
    assert first == resolve(db, session, key, "Refund 1042", "baseline")
    again = turn(db, session, "Refund 1042 again")
    assert again["amount_paise"] == 0
    assert first["amount_paise"] == 79900
    assert any(c["tool"] == "issue_refund" for c in first["tool_calls"])


def test_changed_request(db):
    session = make_session(db, 1042, {"ambiguous": True})
    assert turn(db, session, "Return shirt")["action"] == "clarify"
    assert turn(db, session, "Actually just track 1043")["action"] == "status"


def test_foreign_order(db):
    make_session(db, 5555, {})
    session = make_session(db, 1042, {})
    assert turn(db, session, "Refund 5555")["action"] == "clarify"


@pytest.mark.parametrize(
    "category,age,old,new",
    [("electronics", 9, "refund", "deny"), ("apparel", 14, "refund", "refund")],
)
def test_versions(db, category, age, old, new):
    for version, expected in [(1, old), (2, new)]:
        session = make_session(db, 1042, {"category": category, "age": age})
        assert turn(db, session, "Refund 1042", version)["action"] == expected


def test_festival_window():
    from datetime import date
    from unittest.mock import patch
    from app.policy import decide

    row = dict(
        state="delivered",
        delivered=date(2026, 12, 4),
        category="apparel",
        tier="standard",
        region="metro",
        qty=1,
        paid=79900,
    )
    with patch("app.policy.TODAY", date(2026, 12, 20)):
        assert decide(Intent(intent="refund"), row, None, None, 1).action == "deny"
        assert decide(Intent(intent="refund"), row, None, None, 2).action == "refund"


def test_nvidia_contract(monkeypatch):
    def post(url, **kwargs):
        assert kwargs["json"]["model"].startswith("nvidia/")
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [
                    {"message": {"content": '{"intent":"track","reference":1042}'}}
                ]
            },
        )

    monkeypatch.setenv("NVIDIA_API_KEY", "fixture")
    monkeypatch.setattr(httpx, "post", post)
    assert interpret("track 1042", None, "nvidia").reference == 1042


def test_endpoints(monkeypatch):
    monkeypatch.setenv("AGENT_BACKEND", "baseline")
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert "model" in client.get("/version").json()
    assert client.get("/").status_code == 200
    assert client.post("/demo/sessions").status_code == 201
    key = str(uuid.uuid4())
    result = client.post(
        "/resolve", json={"message": "Refund order 1042", "request_id": key}
    ).json()
    assert result["action"] == "refund"
    assert client.get("/cases/" + result["case_id"]).json() == result
    assert TestClient(app).get("/cases/" + result["case_id"]).status_code == 404
    assert (
        client.post(
            "/resolve", json={"message": "Track 1042", "request_id": key}
        ).status_code
        == 409
    )


def test_concurrent_refund():
    with connect() as db:
        first = make_session(db, 1042, {})
        second = uuid.uuid4()
        db.execute(
            "INSERT INTO sessions(token,customer_id) SELECT %s,customer_id FROM sessions WHERE token=%s",
            (second, first),
        )
    barrier = Barrier(2)

    def worker(session):
        with connect() as db:
            barrier.wait(timeout=10)
            return turn(db, session, "Refund 1042")["amount_paise"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, [first, second])) == [0, 79900]
