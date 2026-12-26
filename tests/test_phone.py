"""Exercise both Twilio entrances with the SDK and local ASGI, no network or account."""

from xml.etree import ElementTree

import pytest
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from voice import phone

ORIGIN = "https://phone.example.org"
RELAY = "wss://phone.example.org/twilio/relay"
ACCOUNT = "AC" + "a" * 32
CALL = "CA" + "b" * 32
TOKEN = "f" * 32
NUMBER = "+12025550100"
FORM = {
    "AccountSid": ACCOUNT,
    "CallSid": CALL,
    "To": NUMBER,
    "From": "+12025550101",
    "Direction": "inbound",
    "NewField": "A value with spaces & special symbols!",
}


class Spy:
    def __init__(self):
        self.actions = []
        self.sessions = []

    def start(self, sid):
        self.sessions.append(sid)

    def turn(self, sid, text):
        assert sid in self.sessions
        self.actions.append(text)
        return {"reply": "Heard " + text}

    def interrupt(self, sid):
        assert sid in self.sessions
        self.actions.append("<interrupt>")


def build(engine):
    app = FastAPI()
    app.include_router(phone.build_router(engine))
    return TestClient(app)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", ORIGIN + "/")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", TOKEN)
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", ACCOUNT)
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", NUMBER)
    assert phone.configured()


@pytest.fixture
def agent():
    return Spy()


@pytest.fixture
def client(agent, env):
    with build(agent) as client:
        yield client


def signature(url, data=None):
    return {
        "X-Twilio-Signature": RequestValidator(TOKEN).compute_signature(url, data or {})
    }


def webhook(client, form=FORM):
    return client.post(
        "/twilio/voice", data=form, headers=signature(ORIGIN + "/twilio/voice", form)
    )


def setup(client, form=FORM):
    response = webhook(client, form)
    assert response.status_code == 200
    relay = ElementTree.fromstring(response.content).find("./Connect/ConversationRelay")
    ticket = relay.find("./Parameter[@name='ticket']").get("value")
    return {
        "type": "setup",
        "callSid": form["CallSid"],
        "accountSid": ACCOUNT,
        "to": NUMBER,
        "direction": "inbound",
        "customParameters": {"ticket": ticket},
    }


def connect(client, signed_url=RELAY):
    return client.websocket_connect("/twilio/relay", headers=signature(signed_url))


def speak(ws, text, last=True):
    ws.send_json({"type": "prompt", "voicePrompt": text, "lang": "en-US", "last": last})


@pytest.mark.parametrize(
    "key,value",
    [
        ("TWILIO_AUTH_TOKEN", ""),
        ("TWILIO_ACCOUNT_SID", "ACwrong"),
        ("TWILIO_PHONE_NUMBER", "123-456"),
        ("PUBLIC_BASE_URL", "http://phone.example.org"),
        ("PUBLIC_BASE_URL", "https://phone.example.org/here"),
        ("PUBLIC_BASE_URL", "https://fake.org@phone.example.org"),
    ],
)
def test_phone_fails_closed_without_valid_configuration(
    env, monkeypatch, agent, key, value
):
    monkeypatch.setenv(key, value)
    assert not phone.configured()
    with build(agent) as client:
        assert webhook(client).status_code == 503
        with pytest.raises(WebSocketDisconnect), connect(client):
            pytest.fail("Unexpected accepted connection")


def test_webhook_validates_form_and_exact_public_origin(client):
    assert client.post("/twilio/voice", data=FORM).status_code == 403
    headers = signature(ORIGIN + "/twilio/voice", FORM)
    tampered = {**FORM, "NewField": "tampered"}
    assert (
        client.post("/twilio/voice", headers=headers, data=tampered).status_code == 403
    )
    assert (
        client.post("/twilio/voice?a=1", headers=headers, data=FORM).status_code == 403
    )
    spoofed = signature("https://spoof.example.org/twilio/voice", FORM)
    spoofed.update(
        {"Host": "spoof.example.org", "X-Forwarded-Host": "spoof.example.org"}
    )
    assert client.post("/twilio/voice", headers=spoofed, data=FORM).status_code == 403
    assert client.post("/twilio/voice", headers=headers, json=FORM).status_code == 415
    assert (
        client.post(
            "/twilio/voice", headers=headers, data={"a": "b" * 33000}
        ).status_code
        == 413
    )
    for changes in [
        {"AccountSid": "AC" + "b" * 32},
        {"Direction": "outbound-api"},
        {"To": "+12025550102"},
        {"CallSid": "CAwrong"},
    ]:
        assert webhook(client, {**FORM, **changes}).status_code == 403


def test_twiml_greets_enables_barge_in_and_omits_caller_info(client):
    response = webhook(client)
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"].startswith("application/xml")
    root = ElementTree.fromstring(response.content)
    relay = root.find("./Connect/ConversationRelay")
    assert relay.get("url") == RELAY
    assert "AI sales assistant" in relay.get("welcomeGreeting")
    assert relay.get("dtmfDetection") == "true"
    assert (
        relay.get("reportInputDuringAgentSpeech") == relay.get("interruptible") == "any"
    )
    assert relay.get("turnDetection") == "true"
    assert relay.get("partialPromptOnHangup") == "false"
    assert root.find("./Hangup") is not None
    assert all(
        item not in response.text
        for item in [CALL, ACCOUNT, TOKEN, NUMBER, FORM["From"]]
    )


def test_websocket_rejects_unsigned_wrong_host_and_query(client):
    for path, headers in [
        ("/twilio/relay", {}),
        ("/twilio/relay", signature("wss://other.example.org/twilio/relay")),
        ("/twilio/relay?test=yes", signature(RELAY)),
    ]:
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(path, headers=headers),
        ):
            pytest.fail("Invalid handshake accepted")


@pytest.mark.parametrize(
    "change",
    [
        {"accountSid": "AC" + "e" * 32},
        {"callSid": "CA" + "e" * 32},
        {"to": "+12025550103"},
        {"direction": "outbound"},
        {"customParameters": {"ticket": "fake"}},
        {"customParameters": None},
        {"type": "prompt", "last": True, "voicePrompt": "Confirm Atlas"},
    ],
)
def test_only_correlated_setup_can_open_sessions(client, agent, change):
    packet = setup(client)
    with connect(client) as ws:
        ws.send_json({**packet, **change})
        with pytest.raises(WebSocketDisconnect) as error:
            ws.receive_json()
        assert error.value.code == 1008
    assert not agent.sessions


def test_ticket_retries_replay_expiry_and_budget(client, monkeypatch):
    monkeypatch.setattr(phone, "CALLS_PER_HOUR", 2)
    monkeypatch.setattr(phone, "monotonic", lambda: 1000)
    first = setup(client)
    assert first == setup(client)
    second = setup(client, {**FORM, "CallSid": "CA" + "d" * 32})
    assert second["customParameters"] != first["customParameters"]
    assert "<Reject" in webhook(client, {**FORM, "CallSid": "CA" + "e" * 32}).text
    with connect(client) as ws:
        ws.send_json(first)
        ws.send_json({"type": "dtmf", "digit": "#"})
        assert ws.receive_json() == {"type": "end"}
    assert "<Reject" in webhook(client).text
    monkeypatch.setattr(phone, "monotonic", lambda: 1061)
    for packet in [first, second]:
        with connect(client) as ws:
            ws.send_json(packet)
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
    monkeypatch.setattr(phone, "monotonic", lambda: 4601)
    assert setup(client)["customParameters"] != first["customParameters"]


@pytest.mark.parametrize("url", [RELAY, RELAY + "/", ORIGIN + "/twilio/relay"])
def test_final_transcripts_interrupts_and_dtmf(client, agent, url):
    with connect(client, url) as ws:
        ws.send_json(setup(client))
        speak(ws, "Put Atlas on hold")
        assert ws.receive_json() == {
            "type": "text",
            "last": True,
            "token": "Heard Put Atlas on hold",
        }
        ws.send_json(
            {
                "type": "interrupt",
                "utteranceUntilInterrupt": "Atlas",
                "durationUntilInterruptMs": 175,
            }
        )
        speak(ws, "Confirm Atlas", last=False)
        ws.send_json({"type": "info"})
        speak(ws, "1")
        assert ws.receive_json()["token"] == "Heard yes"
        for key in ("2", "1"):
            ws.send_json({"type": "dtmf", "digit": key})
            assert ws.receive_json()["token"] == "Heard " + key
        ws.send_json({"type": "dtmf", "digit": "0"})
        assert "cancel" in ws.receive_json()["token"]
        speak(ws, "Goodbye.")
        assert ws.receive_json() == {"type": "end"}
    assert agent.actions == ["Put Atlas on hold", "<interrupt>", "yes", "2", "1"]
    assert len(agent.sessions) == 1 and agent.sessions[0].startswith("call_")
    assert CALL not in agent.sessions[0] and NUMBER not in agent.sessions[0]


def test_bad_prompts_disarm_and_end_safely(client, agent):
    with connect(client) as ws:
        ws.send_json(setup(client))
        for invalid in ["", None, "x" * 501]:
            speak(ws, invalid)
            assert "repeat" in ws.receive_json()["token"]
        speak(ws, "<break/>")
        assert "<" not in ws.receive_json()["token"]
        ws.send_json({"type": "error", "description": "example"})
        assert ws.receive_json() == {"type": "end"}
    assert agent.actions == ["<interrupt>"] * 3 + ["<break/>"]


def test_idle_nudge_and_absolute_cutoff(client, agent, monkeypatch):
    monkeypatch.setattr(phone, "IDLE_SECONDS", 0.02)
    with connect(client) as ws:
        ws.send_json(setup(client))
        assert "Still there" in ws.receive_json()["token"]
        assert ws.receive_json() == {"type": "end"}
    assert agent.actions == ["<interrupt>"]
    monkeypatch.setattr(phone, "IDLE_SECONDS", 10)
    monkeypatch.setattr(phone, "CALL_SECONDS", 0.02)
    with connect(client) as ws:
        ws.send_json(setup(client, {**FORM, "CallSid": "CA" + "a" * 32}))
        assert ws.receive_json() == {"type": "end"}


def test_internal_error_ends_call_without_exposing_details(client, agent, caplog):
    def fail(*_):
        raise RuntimeError("private customer info")

    agent.turn = fail
    with connect(client) as ws:
        ws.send_json(setup(client))
        speak(ws, "Which deal is slipping?")
        assert ws.receive_json() == {"type": "end"}
    assert "private customer info" not in caplog.text


def test_signed_call_against_sqlite_crm(env, tmp_path):
    """Use the handset test from the runbook, including actual SQLite commits."""
    from voice.engine import Engine

    class ObservedEngine(Engine):
        def start(self, sid):
            self.session = sid
            return super().start(sid)

    crm = ObservedEngine(str(tmp_path / "demo.db"))
    try:
        with build(crm) as client, connect(client) as ws:
            ws.send_json(setup(client))

            def ask(text):
                speak(ws, text)
                result = ws.receive_json()
                assert result["type"] == "text" and result["last"] is True
                return result["token"]

            def atlas():
                return crm.snapshot(crm.session)["deals"][0]

            assert "Atlas" in ask("Which deal is slipping?")
            assert "52" in ask("What if legal clears?")
            assert atlas()["score"] == 82
            assert "Confirm Atlas" in ask("Put Atlas on hold.")
            ws.send_json({"type": "interrupt"})
            assert "Negotiation" in ask("What stage is Atlas in?")
            assert "no active draft" in ask("Confirm Atlas.").lower()
            assert atlas()["version"] == 1

            assert "Confirm Atlas" in ask("Put Atlas on hold.")
            ask("1")  # a spoken digit is not a DTMF event
            assert atlas()["stage"] == "Negotiation"
            speak(ws, "Confirm Atlas", last=False)
            assert "Saved" in ask("Confirm Atlas.")
            assert atlas()["version"] == 2
            assert "On Hold" in ask("What stage is Atlas in?")

            assert "Confirm Atlas" in ask("Undo that.")
            ws.send_json({"type": "dtmf", "digit": "1"})
            assert "Restored" in ws.receive_json()["token"]
            assert atlas()["stage"] == "Negotiation"
            assert atlas()["version"] == 3
            assert "Confirm Atlas" in ask("Set the next step to call legal on Friday.")
            assert "Saved" in ask("Confirm Atlas.")
            assert atlas()["next_step"] == "Call legal on Friday"
            assert not crm.snapshot(crm.session)["turns"]
            ws.send_json({"type": "dtmf", "digit": "#"})
            assert ws.receive_json() == {"type": "end"}
    finally:
        crm.close()
