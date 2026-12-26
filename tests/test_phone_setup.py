"""Exercise the launch CLI offline, including the real FastAPI TwiML and WS handlers."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts import phone_setup as cli
from voice.engine import Engine
from voice.phone import build_router

ORIGIN = "https://voice.example.org"
WEBHOOK = ORIGIN + "/twilio/voice"
ACCOUNT = "AC" + "a" * 32
PHONE = "+12025550101"
TOKEN = "b" * 32
NOW = datetime.now(UTC)


@pytest.fixture()
def setup(monkeypatch):
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **kw: None)
    for key, value in {
        "PUBLIC_BASE_URL": ORIGIN + "/",
        "TWILIO_ACCOUNT_SID": ACCOUNT,
        "TWILIO_PHONE_NUMBER": PHONE,
        "TWILIO_AUTH_TOKEN": TOKEN,
    }.items():
        monkeypatch.setenv(key, value)
    number = SimpleNamespace(
        sid="PN" + "c" * 32,
        phone_number=PHONE,
        account_sid=ACCOUNT,
        capabilities={"voice": True},
        voice_receive_mode="voice",
        voice_application_sid=None,
        trunk_sid=None,
        voice_method="POST",
        voice_url=WEBHOOK,
        voice_fallback_url=None,
        status_callback=None,
        voice_caller_id_lookup=False,
        date_updated=NOW - timedelta(hours=1),
        update=Mock(),
    )
    factory = Mock()
    factory.return_value.api.v2010.accounts.return_value.fetch.return_value = (
        SimpleNamespace(sid=ACCOUNT, status="active", type="Full")
    )
    factory.return_value.incoming_phone_numbers.list.return_value = [number]
    monkeypatch.setattr(cli, "Client", factory)
    # Fail closed on accidental requests to external services.
    monkeypatch.setattr(cli, "httpx", Mock(side_effect=AssertionError))
    monkeypatch.setattr(cli, "connect", Mock(side_effect=AssertionError))
    return number, factory


def test_offline_by_default(setup, capsys):
    _, factory = setup
    assert cli.main([]) == 0
    assert cli.main(["--check"]) == 0
    factory.assert_not_called()
    cli.httpx.get.assert_not_called()
    assert PHONE not in capsys.readouterr().out


@pytest.mark.parametrize(
    "origin",
    [
        "",
        "http://example.org",
        "https://your-host.example",
        "https://secret@voice.example.org",
        ORIGIN + "?token=abc",
        ORIGIN + "/foo",
    ],
)
def test_bad_settings_stop_before_network(setup, origin, monkeypatch, capsys):
    monkeypatch.setenv("PUBLIC_BASE_URL", origin)
    assert cli.main(["--configure"]) == 1
    assert "PUBLIC_BASE_URL" in capsys.readouterr().err
    setup[1].assert_not_called()


def test_signed_probe_against_app(setup, monkeypatch):
    number, factory = setup
    engine = Engine(":memory:")
    app = FastAPI()
    app.include_router(build_router(engine))

    @app.get("/health")
    def health():
        return {"ok": True, "phone_configured": True}

    with TestClient(app, base_url=ORIGIN) as http:

        @contextmanager
        def local_ws(url, additional_headers, **kwargs):
            assert url == ORIGIN.replace("https:", "wss:") + "/twilio/relay"
            with http.websocket_connect(
                "/twilio/relay", headers=additional_headers
            ) as ws:
                yield SimpleNamespace(
                    send=ws.send_text, recv=lambda timeout: ws.receive_text()
                )

        shim = SimpleNamespace(
            get=lambda url, timeout: http.get(url),
            post=lambda url, timeout, **kw: http.post(url, **kw),
        )
        monkeypatch.setattr(cli, "httpx", shim)
        monkeypatch.setattr(cli, "connect", local_ws)
        assert cli.main(["--verify"]) == 0
        assert cli.main(["--configure"]) == 0
    engine.close()
    number.update.assert_not_called()
    factory.return_value.calls.create.assert_not_called()


@pytest.mark.parametrize(
    "attribute,value",
    [
        ("capabilities", {"voice": False}),
        ("voice_receive_mode", "fax"),
        ("account_sid", "other"),
        ("phone_number", "+12025550111"),
        ("voice_application_sid", "AP123"),
        ("trunk_sid", "TK123"),
        ("voice_url", "https://demo.twilio.com/welcome/voice/other"),
        ("voice_fallback_url", "https://elsewhere.example.org"),
        ("status_callback", "https://callback.example.org"),
        ("voice_caller_id_lookup", True),
    ],
)
def test_never_replace_other_routes(setup, monkeypatch, attribute, value):
    number, _ = setup
    number.voice_url = None
    setattr(number, attribute, value)
    monkeypatch.setattr(cli, "probe", Mock())
    assert cli.main(["--configure"]) == 1
    number.update.assert_not_called()


@pytest.mark.parametrize(
    "field,value", [("type", "Trial"), ("status", "suspended"), ("sid", "other")]
)
def test_ineligible_account_stops_before_number_lookup(setup, field, value):
    number, factory = setup
    client = factory.return_value
    setattr(client.api.v2010.accounts.return_value.fetch.return_value, field, value)
    assert cli.main(["--configure"]) == 1
    client.incoming_phone_numbers.list.assert_not_called()
    number.update.assert_not_called()


def test_configure_writes_only_two_fields_then_reads_back(setup, monkeypatch):
    number, factory = setup
    number.voice_url = "https://demo.twilio.com/welcome/voice/"
    number.update.side_effect = lambda **kw: vars(number).update(kw)
    monkeypatch.setattr(cli, "probe", Mock())
    assert cli.main(["--verify"]) == 1
    number.update.assert_not_called()
    assert cli.main(["--configure"]) == 0
    assert cli.main(["--configure"]) == 0
    number.update.assert_called_once_with(voice_url=WEBHOOK, voice_method="POST")
    factory.return_value.incoming_phone_numbers.create.assert_not_called()


def test_readback_failure_is_not_success(setup, monkeypatch):
    number, _ = setup
    number.voice_url = ""
    monkeypatch.setattr(cli, "probe", Mock())
    assert cli.main(["--configure"]) == 1
    number.update.assert_called_once()


def test_probe_failure_redacts_network_errors(setup, capsys):
    number, _ = setup
    number.voice_url = None
    cli.httpx.get.side_effect = RuntimeError(f"{TOKEN}-{PHONE}-{ACCOUNT}")
    assert cli.main(["--configure"]) == 1
    number.update.assert_not_called()
    assert TOKEN not in capsys.readouterr().err


def test_reports_only_recent_inbound_metadata(setup, capsys):
    number, factory = setup
    calls = factory.return_value.calls.list
    valid = {
        "direction": "inbound",
        "status": "completed",
        "to": PHONE,
        "account_sid": ACCOUNT,
        "phone_number_sid": number.sid,
        "start_time": NOW,
        "duration": "16",
        "_from": "+12025550199",
    }
    calls.return_value = [
        SimpleNamespace(**(valid | change))
        for change in [
            {"direction": "outbound-api"},
            {"duration": "0"},
            {"status": "busy"},
            {"to": "other"},
            {"phone_number_sid": "other"},
            {"account_sid": "other"},
            {"start_time": NOW - timedelta(hours=2)},
        ]
    ]
    assert cli.main(["--evidence"]) == 1
    calls.return_value.append(SimpleNamespace(**valid))
    assert cli.main(["--evidence"]) == 0
    assert calls.call_args.kwargs == {
        "to": PHONE,
        "status": "completed",
        "start_time_after": number.date_updated,
        "limit": 50,
    }
    output = capsys.readouterr().out
    assert "sample: 1" in output and "seconds: 16" in output
    for secret in (ACCOUNT, TOKEN, PHONE, number.sid, valid["_from"]):
        assert secret not in output
    cli.httpx.get.assert_not_called()
    number.update.assert_not_called()
