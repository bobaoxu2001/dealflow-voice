"""Run the same CRM engine behind a browser sandbox and Twilio ConversationRelay."""

import asyncio
import os
import secrets
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import monotonic

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import phone, semantic
from .engine import Engine
from .preview import Preview

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


class Cursor(BaseModel):
    checkpoint: str | None = Field(default=None, max_length=24576)


class Turn(Cursor):
    text: str = Field(min_length=1, max_length=350, pattern=r"\S")


def create_app(db_path=None):
    engine = Engine(db_path or os.getenv("DB_PATH", str(ROOT / "voice.db")))
    key = os.getenv("DEMO_SESSION_KEY")
    preview = Preview(key) if key else None
    quota: dict[str, deque] = {}

    async def clean():
        while True:
            await asyncio.sleep(300)
            await asyncio.to_thread(engine.purge, 3600)
            quota.clear()

    @asynccontextmanager
    async def lifespan(app):
        semantic.load()
        try:
            engine.purge(3600)
            cleanup = asyncio.create_task(clean())
            try:
                yield
            finally:
                cleanup.cancel()
                with suppress(asyncio.CancelledError):
                    await cleanup
        finally:
            engine.close()
            quota.clear()

    app = FastAPI(
        title="DealFlow Voice",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.include_router(phone.build_router(engine))

    @app.middleware("http")
    async def headers(req: Request, call_next):
        url = req.url.path
        if url.startswith("/api/"):
            if (
                not req.headers.get("content-length", "0").isdigit()
                or int(req.headers.get("content-length", "0"))
                > (28672 if preview else 4096)
                or req.headers.get("transfer-encoding")
            ):
                return JSONResponse({"detail": "Request too large"}, status_code=413)
            key = req.client.host if req.client else "-"
            if len(quota) > 4096 and key not in quota:
                return JSONResponse({"detail": "Busy"}, status_code=429)
            window = quota.setdefault(key, deque())
            now = monotonic()
            while window and window[0] < now - 60:
                window.popleft()
            if len(window) >= 150:
                return JSONResponse({"detail": "Too many turns"}, status_code=429)
            window.append(now)
        resp = await call_next(req)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'self' https://huggingface.co"
        )
        return resp

    @app.get("/health")
    def health():
        return {
            "ok": True,
            "phone_configured": phone.configured(),
            "model": semantic.model_name(),
        }

    def identify(request: Request):
        bearer = request.headers.get("Authorization", "")
        if (
            not bearer.startswith("Bearer ")
            or len(bearer) != 50
            or not bearer.isascii()
        ):
            raise HTTPException(401, "Start a new session")
        return "web_" + bearer[7:]

    @app.exception_handler(KeyError)
    async def missing(_, __):
        return JSONResponse(
            {"detail": "Session expired. Start a new session."}, status_code=404
        )

    @app.post("/api/session")
    def begin():
        token = secrets.token_urlsafe(32)
        show = os.getenv("SHOW_PHONE", "").lower() == "true" and phone.configured()
        return {
            **(
                preview.step("web_" + token)
                if preview
                else engine.start("web_" + token)
            ),
            "token": token,
            "model": semantic.model_name(),
            "number": os.getenv("TWILIO_PHONE_NUMBER") if show else None,
        }

    def step(request, cursor, action, text=""):
        sid = identify(request)
        if preview:
            if not cursor.checkpoint:
                raise HTTPException(404, "Start a new session")
            return preview.step(sid, cursor.checkpoint, action, text)
        if action == "turn":
            return engine.turn(sid, text)
        if action == "interrupt":
            return engine.interrupt(sid)
        return engine.snapshot(sid)

    @app.post("/api/snapshot")
    def snapshot(request: Request, cursor: Cursor):
        return step(request, cursor, "snapshot")

    @app.get("/api/session")
    def state(request: Request):
        return engine.snapshot(identify(request))

    @app.delete("/api/session")
    def reset(request: Request):
        engine.delete(identify(request))
        return {"ok": True}

    @app.post("/api/turn")
    def turn(request: Request, user: Turn):
        return step(request, user, "turn", user.text.strip())

    @app.post("/api/interrupt")
    def interrupt(request: Request, cursor: Cursor | None = None):
        return step(request, cursor or Cursor(), "interrupt")

    app.mount("/", StaticFiles(directory=ROOT / "public", html=True, check_dir=False))
    return app


app = create_app()
