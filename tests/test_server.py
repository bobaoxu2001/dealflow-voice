import pytest
from fastapi.testclient import TestClient

from voice.server import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    with TestClient(create_app(str(tmp_path / "deals.db"))) as c:
        yield c


def test_health_no_secrets(client):
    res = client.get("/health")
    assert res.json()["ok"] and not res.json()["phone_configured"]
    assert client.get("/").status_code == 200
    assert client.get("/.env").status_code == 404
    assert "no-store" in res.headers["cache-control"]
    assert client.post("/twilio/voice").status_code == 503


def test_private_sessions(client):
    a, b = [client.post("/api/session").json() for _ in range(2)]
    assert not a["number"] and a["token"] != b["token"]

    def auth(session):
        return {"Authorization": "Bearer " + session["token"]}

    def ask(text):
        return client.post("/api/turn", json={"text": text}, headers=auth(a)).json()

    assert client.get("/api/session").status_code == 401
    assert ask("Which deal is slipping?")["selected"] == "atlas"
    assert ask("What if legal clears?")["scenario"]["score"] == 52
    assert ask("Put Atlas on hold")["pending"]["after"] == "On Hold"
    assert (
        ask("Actually, set the next step to call legal on Friday")["pending"]["field"]
        == "next_step"
    )
    saved = ask("Confirm Atlas")["deals"][0]
    assert saved["version"] == 2 and saved["stage"] == "Negotiation"
    assert "call legal on friday" in saved["next_step"].lower()
    assert (
        client.get("/api/session", headers=auth(b)).json()["deals"][0]["version"] == 1
    )
    assert ask("Undo that")["pending"]
    assert not client.post("/api/interrupt", headers=auth(a)).json()["pending"]
    assert ask("Confirm Atlas")["deals"][0]["version"] == 2
    client.delete("/api/session", headers=auth(a))
    assert client.get("/api/session", headers=auth(a)).status_code == 404


def test_bounded_input(client):
    assert client.post("/api/turn", json={"text": "x" * 5000}).status_code == 413
    assert client.post("/api/turn", json={"text": " "}).status_code == 422
