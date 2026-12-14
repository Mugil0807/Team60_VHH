import os
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import Cookie, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.interpret import MODEL, ProviderError
from app.store import ROOT, connect, make_session
from app.workflow import MissingSession, RequestConflict, resolve

app = FastAPI(title="Parcel Desk", version="1.0")
Token = Annotated[UUID | None, Cookie(alias="parcel_session")]


class Turn(BaseModel):
    message: str = Field(min_length=1, max_length=1500)
    request_id: UUID


@app.exception_handler(psycopg.Error)
def database_unavailable(request: Request, exc: psycopg.Error):
    return JSONResponse(
        status_code=503, content={"detail": "Database unavailable. Please retry."}
    )


@app.get("/")
def home():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/health")
def health():
    try:
        with connect() as db:
            db.execute("SELECT 1 FROM sessions LIMIT 0")
        return {"status": "ready"}
    except (psycopg.Error, KeyError):
        raise HTTPException(503, "Database unavailable or schema missing.")


@app.get("/version")
def version():
    return {
        "commit": os.getenv("RENDER_GIT_COMMIT") or os.getenv("GIT_SHA", "development"),
        "model": MODEL,
        "backend": os.getenv("AGENT_BACKEND", "nvidia"),
        "policy": 2,
    }


@app.post("/demo/sessions", status_code=201)
def start(response: Response):
    with connect() as db:
        token = make_session(db, 1042, {"ambiguous": True})
    response.set_cookie(
        "parcel_session",
        str(token),
        httponly=True,
        samesite="strict",
        secure=os.getenv("COOKIE_SECURE", "false").lower() == "true",
    )
    return {"orders": [1042, 1043]}


@app.post("/resolve")
def handle(turn: Turn, parcel_session: Token = None):
    if not parcel_session:
        raise HTTPException(401, "Start a demo session first.")
    if not turn.message.strip():
        raise HTTPException(422, "Enter a support request.")
    try:
        with connect() as db:
            return resolve(
                db,
                parcel_session,
                turn.request_id,
                turn.message.strip(),
                os.getenv("AGENT_BACKEND", "nvidia"),
            )
    except MissingSession:
        raise HTTPException(401, "Start a fresh demo session.")
    except RequestConflict:
        raise HTTPException(409, "This request ID belongs to a different message.")
    except ProviderError as exc:
        raise HTTPException(503, str(exc))
    except psycopg.Error:
        raise HTTPException(
            503, "Database operation unavailable. Retry with the same request ID."
        )


@app.get("/cases/{case_id}")
def case(case_id: UUID, parcel_session: Token = None):
    with connect() as db:
        row = db.execute(
            "SELECT receipt FROM cases WHERE id=%s AND session_id=%s",
            (case_id, parcel_session),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Case unavailable.")
        return row["receipt"]
