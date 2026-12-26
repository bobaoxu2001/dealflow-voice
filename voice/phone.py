"""Inbound Twilio Conversation Relay. Use one worker for the one-use call tickets."""

import asyncio
import json
import logging
import os
import re
import secrets
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import parse_qsl

from fastapi import (
    APIRouter,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from starlette.datastructures import FormData
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import VoiceResponse

log = logging.getLogger(__name__)

CALL_SECONDS = 240
IDLE_SECONDS = 35
TURN_LIMIT = 24
CALLS_PER_HOUR = 18
TICKET_SECONDS = 60
WELCOME = (
    "This is DealFlow, your AI sales assistant. We're using sample deals. "
    "Try asking, which deal is slipping?"
)


@dataclass(frozen=True)
class _Config:
    origin: str
    account: str = field(repr=False)
    number: str = field(repr=False)
    token: str = field(repr=False)

    @classmethod
    def load(cls):
        return cls(
            os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/"),
            os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
            os.getenv("TWILIO_PHONE_NUMBER", "").strip(),
            os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
        )

    @property
    def ready(self) -> bool:
        return bool(
            re.fullmatch(r"[0-9a-fA-F]{32}", self.token)
            and re.fullmatch(
                r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
                self.origin,
            )
            and re.fullmatch(r"AC[0-9a-fA-F]{32}", self.account)
            and re.fullmatch(r"\+[1-9][0-9]{7,14}", self.number)
        )


def configured() -> bool:
    """Configuration presence only. A valid setup still requires a live call test."""
    return _Config.load().ready


class _Tickets:
    """Accessed only on the ASGI event loop. No await between check and consume."""

    def __init__(self):
        self.entries: dict[str, tuple[float, str | None]] = {}

    def issue(self, call: str) -> str | None:
        now = monotonic()
        self.entries = {k: v for k, v in self.entries.items() if now - v[0] < 3600}
        if call in self.entries:  # allow a webhook retry to retrieve the same ticket
            issued, ticket = self.entries[call]
            return ticket if now - issued < TICKET_SECONDS else None
        if len(self.entries) >= CALLS_PER_HOUR:
            return None
        ticket = secrets.token_urlsafe(24)
        self.entries[call] = (now, ticket)
        return ticket

    def consume(self, setup: dict, cfg: _Config) -> bool:
        params = setup.get("customParameters")
        call = setup.get("callSid")
        if not (
            setup.get("type") == "setup"
            and setup.get("direction") == "inbound"
            and setup.get("accountSid") == cfg.account
            and setup.get("to") == cfg.number
            and isinstance(call, str)
            and isinstance(params, dict)
        ):
            return False
        issued, ticket = self.entries.get(call, (0, None))
        if (
            not ticket
            or monotonic() - issued >= TICKET_SECONDS
            or params.get("ticket") != ticket
        ):
            return False
        self.entries[call] = (issued, None)
        return True


def _twiml(relay: str, ticket: str | None) -> Response:
    response = VoiceResponse()
    if ticket:
        connection = response.connect().conversation_relay(
            url=relay,
            language="en-US",
            welcome_greeting=WELCOME,
            welcome_greeting_interruptible="any",
            hints="DealFlow,Atlas,Beacon,Cedar,legal review,on hold,next step",
            dtmf_detection=True,
            interruptible="any",
            report_input_during_agent_speech="any",
            preemptible=True,
            echo_prompt_filtering=True,
            turn_detection=True,
            speechTimeout=1200,
            partial_prompt_on_hangup=False,
        )
        connection.parameter(name="ticket", value=ticket)
        response.say("Thanks for trying DealFlow. Goodbye.")
        response.hangup()
    else:
        response.reject(reason="busy")
    return Response(
        str(response),
        media_type="application/xml",
        headers={"Cache-Control": "no-store"},
    )


async def _read(ws: WebSocket) -> dict:
    frame = await ws.receive()
    if frame["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(frame["code"])
    raw = frame.get("text")
    if not raw or len(raw) > 16_384:
        raise ValueError("Invalid event frame")
    message = json.loads(raw)
    if not isinstance(message, dict):
        raise TypeError("Invalid event")
    return message


async def _speak(ws: WebSocket, reply: str):
    # Do not interpret markup in a caller-dictated next step as SSML.
    plain = reply.replace("<", " ").replace(">", " ")
    await ws.send_json({"type": "text", "token": plain, "last": True})


async def _converse(ws: WebSocket, engine, sid: str):
    await asyncio.to_thread(engine.start, sid)
    turns = 0
    nudged = False
    while turns < TURN_LIMIT:
        try:
            event = await asyncio.wait_for(_read(ws), timeout=IDLE_SECONDS)
        except TimeoutError:
            if nudged:
                return
            await asyncio.to_thread(engine.interrupt, sid)
            await _speak(
                ws, "Still there? Try asking about Atlas, or press pound to finish."
            )
            nudged = True
            continue

        kind = event.get("type")
        if kind == "interrupt":
            # A cut-off readback must not leave an armed change behind.
            await asyncio.to_thread(engine.interrupt, sid)
            continue
        if kind in ("error", "setup", "end"):
            return
        if kind == "prompt" and event.get("last") is True:
            text = event.get("voicePrompt")
            if not isinstance(text, str) or not text.strip() or len(text) > 500:
                await asyncio.to_thread(engine.interrupt, sid)
                await _speak(
                    ws, "I lost that. Please repeat the request in one short sentence."
                )
                continue
            text = text.strip()
            if re.fullmatch(
                r"(?:goodbye|bye|hang up|end (?:the )?call)[.!?]*", text, re.IGNORECASE
            ):
                return
            if text == "1":
                text = "yes"  # only a physical keypad event gets the DTMF shortcut
        elif kind == "dtmf":
            text = event.get("digit")
            if text == "#":
                return
            if text not in ("1", "2"):
                await _speak(
                    ws,
                    "Press one to confirm a pending change, two to cancel, or pound to end.",
                )
                continue
        else:
            continue  # No action on partial transcripts, telemetry or unknown events.

        nudged = False
        turns += 1
        state = await asyncio.to_thread(engine.turn, sid, text)
        await _speak(ws, state["reply"])


def build_router(engine) -> APIRouter:
    cfg = _Config.load()
    validator = RequestValidator(cfg.token)
    tickets = _Tickets()
    router = APIRouter()
    target = cfg.origin + "/twilio/relay"
    relay = target.replace("https://", "wss://", 1)

    @router.post("/twilio/voice", include_in_schema=False)
    async def inbound(request: Request):
        if not cfg.ready:
            raise HTTPException(503, "Phone service unavailable")
        signature = request.headers.get("x-twilio-signature")
        if not signature or request.scope["query_string"]:
            raise HTTPException(403)
        if (
            request.headers.get("content-type", "").split(";")[0]
            != "application/x-www-form-urlencoded"
        ):
            raise HTTPException(415)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 32_768:
                raise HTTPException(413)
        try:
            params = FormData(
                parse_qsl(body.decode(), keep_blank_values=True, max_num_fields=256)
            )
        except ValueError:
            raise HTTPException(400) from None
        if not (
            validator.validate(cfg.origin + "/twilio/voice", params, signature)
            and params.get("AccountSid") == cfg.account
            and params.get("To") == cfg.number
            and params.get("Direction") == "inbound"
            and re.fullmatch(r"CA[0-9A-Fa-f]{32}", params.get("CallSid", ""))
            and all(
                len(params.getlist(k)) == 1
                for k in ("CallSid", "AccountSid", "To", "Direction")
            )
        ):
            raise HTTPException(403)
        return _twiml(relay, tickets.issue(params["CallSid"]))

    @router.websocket("/twilio/relay")
    async def conversation(ws: WebSocket):
        # Validate against our public endpoint, never proxy-controlled Host/Forwarded.
        # Support a signed WSS URL or its HTTPS upgrade, including Twilio's slash variant.
        signature = ws.headers.get("x-twilio-signature", "")
        if (
            not cfg.ready
            or ws.scope["query_string"]
            or not signature
            or not any(
                validator.validate(url, {}, signature)
                for url in (relay, relay + "/", target, target + "/")
            )
        ):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            setup = await asyncio.wait_for(_read(ws), timeout=5)
            if not tickets.consume(setup, cfg):
                await ws.close(code=1008)
                return
            del setup
            sid = "call_" + secrets.token_urlsafe(24)
            try:
                async with asyncio.timeout(CALL_SECONDS):
                    await _converse(ws, engine, sid)
            except TimeoutError:
                pass
            except WebSocketDisconnect:
                return
            except Exception as exc:  # noqa: BLE001 -- do not leak caller data from engine errors
                # Caller speech and identifiers can appear in exception strings.
                log.warning("Call stopped (%s)", type(exc).__name__)
            await ws.send_json({"type": "end"})
            await ws.close()
        except WebSocketDisconnect:
            pass
        except (ValueError, TypeError, RecursionError, TimeoutError):
            await ws.close(code=1008)

    return router
