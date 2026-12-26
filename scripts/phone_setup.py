"""Check DealFlow Voice or connect a dedicated Twilio number. Never dials or buys."""

import argparse
import json
import os
import re
import secrets
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

import httpx
from dotenv import load_dotenv
from twilio.base.exceptions import TwilioRestException
from twilio.http.http_client import TwilioHttpClient
from twilio.request_validator import RequestValidator
from twilio.rest import Client
from websockets.sync.client import connect


class CheckFailed(Exception):
    """A diagnostic safe to print. Never include request bodies or identities."""


@dataclass(frozen=True)
class Settings:
    origin: str
    account: str = field(repr=False)
    token: str = field(repr=False)
    phone: str = field(repr=False)

    @property
    def webhook(self):
        return self.origin + "/twilio/voice"

    @classmethod
    def load(cls):
        load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        patterns = {
            "PUBLIC_BASE_URL": rf"https://(?:{label}\.)+[a-z]{{2,63}}/?",
            "TWILIO_ACCOUNT_SID": r"AC[0-9a-fA-F]{32}",
            "TWILIO_AUTH_TOKEN": r"[0-9a-fA-F]{32}",
            "TWILIO_PHONE_NUMBER": r"\+[1-9][0-9]{7,14}",
        }
        bad = [k for k, p in patterns.items() if not re.fullmatch(p, os.getenv(k, ""))]
        if (
            os.getenv("PUBLIC_BASE_URL", "").rstrip("/").endswith(".example")
            and "PUBLIC_BASE_URL" not in bad
        ):
            bad.append("PUBLIC_BASE_URL")
        if bad:
            raise CheckFailed("Missing or malformed " + ", ".join(bad))
        return cls(*(os.environ[k].rstrip("/") for k in patterns))


def probe(settings):
    """Exercise both transports without Twilio placing a call or touching a real caller."""
    health = (
        httpx.get(settings.origin + "/health", timeout=12).raise_for_status().json()
    )
    if health.get("ok") is not True or health.get("phone_configured") is not True:
        raise CheckFailed("Health check failed. Verify the server environment.")

    validator = RequestValidator(settings.token)
    form = {
        "AccountSid": settings.account,
        "CallSid": "CA" + secrets.token_hex(16),
        "Direction": "inbound",
        "To": settings.phone,
    }
    url = settings.webhook
    if httpx.post(url, data=form, timeout=10).status_code not in (401, 403):
        raise CheckFailed("Unsigned webhook did not return 401 or 403.")
    headers = {"X-Twilio-Signature": validator.compute_signature(url, form)}
    response = httpx.post(url, data=form, headers=headers, timeout=10)
    if response.status_code != 200:
        raise CheckFailed("Signed webhook failed. Check the origin and credentials.")
    root = ElementTree.fromstring(response.content)
    relay = root.find("./Connect/ConversationRelay")
    socket = settings.origin.replace("https://", "wss://") + "/twilio/relay"
    if root.tag != "Response" or relay is None or relay.get("url") != socket:
        raise CheckFailed(
            "Expected ConversationRelay on this deployment's WSS endpoint."
        )
    ticket = relay.find("./Parameter[@name='ticket']")
    if ticket is None or not ticket.get("value"):
        raise CheckFailed("Missing single-use relay ticket.")

    setup = {
        "type": "setup",
        "sessionId": "VX" + secrets.token_hex(16),
        "accountSid": settings.account,
        "callSid": form["CallSid"],
        "direction": "inbound",
        "to": settings.phone,
        "customParameters": {"ticket": ticket.get("value")},
    }
    prompt = {
        "type": "prompt",
        "voicePrompt": "Which deal is slipping?",
        "lang": "en-US",
        "last": True,
    }
    headers = {"X-Twilio-Signature": validator.compute_signature(socket, {})}
    with connect(
        socket, additional_headers=headers, open_timeout=10, close_timeout=2
    ) as ws:
        ws.send(json.dumps(setup))
        ws.send(json.dumps(prompt))
        reply = json.loads(ws.recv(timeout=10))
        if reply.get("type") != "text" or "atlas" not in reply.get("token", "").lower():
            raise CheckFailed(
                "Relay failed to identify Atlas on a synthetic risk query."
            )
    print("Synthetic HTTPS and WSS checks passed. Live call audio remains untested.")


def owned_number(client, settings):
    matches = client.incoming_phone_numbers.list(phone_number=settings.phone, limit=2)
    if len(matches) != 1:
        raise CheckFailed("Select one existing number owned by this Twilio account.")
    number = matches[0]
    if number.account_sid != settings.account or number.phone_number != settings.phone:
        raise CheckFailed("Account or number mismatch.")
    voice = (number.capabilities or {}).get("voice")
    if voice is not True or number.voice_receive_mode == "fax":
        raise CheckFailed("Select a voice-capable number in voice mode.")
    if number.voice_application_sid or number.trunk_sid:
        raise CheckFailed("This number routes through an application or SIP trunk.")
    return number


def bound(number, settings):
    return number.voice_url == settings.webhook and number.voice_method == "POST"


def configure(client, settings):
    # Re-read immediately before updating. Only replace an empty or stock demo URL.
    number = owned_number(client, settings)
    if bound(number, settings):
        return
    if (number.voice_url or "").rstrip("/") not in (
        "",
        "https://demo.twilio.com/welcome/voice",
    ) or (
        number.voice_fallback_url
        or number.status_callback
        or number.voice_caller_id_lookup
    ):
        raise CheckFailed("Existing voice configuration detected. Use a spare number.")
    number.update(voice_url=settings.webhook, voice_method="POST")
    if not bound(owned_number(client, settings), settings):
        raise CheckFailed(
            "Update sent. Recheck the number in Twilio Console before retrying."
        )
    print("Webhook updated and verified by reading the number back.")


def evidence(client, number):
    # Restrict both the REST query and the local results. Never print a call or its SID.
    cutoff = datetime.now(UTC) - timedelta(hours=24)
    if number.date_updated:
        cutoff = max(cutoff, number.date_updated)
    calls = client.calls.list(
        to=number.phone_number, status="completed", start_time_after=cutoff, limit=50
    )
    durations = [
        int(call.duration)
        for call in calls
        if call.direction == "inbound"
        and call.status == "completed"
        and call.to == number.phone_number
        and call.account_sid == number.account_sid
        and call.phone_number_sid == number.sid
        and call.start_time
        and call.start_time >= cutoff
        and str(call.duration).isdigit()
        and int(call.duration) > 0
    ]
    if not durations:
        raise CheckFailed(
            "No qualifying inbound call in the sample. Check call and number update times."
        )
    print(
        f"Completed inbound calls in sample: {len(durations)}. Total seconds: {sum(durations)}."
    )
    print("Metadata only. Confirm conversation quality and CRM changes separately.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--check", action="store_true", help="validate local settings offline (default)"
    )
    action.add_argument(
        "--verify",
        action="store_true",
        help="read Twilio routing and run synthetic HTTPS/WSS probes",
    )
    action.add_argument(
        "--configure",
        action="store_true",
        help="probe and bind a spare owned number to this deployment",
    )
    action.add_argument(
        "--evidence",
        action="store_true",
        help="summarize up to 50 recent completed calls on this route",
    )
    args = parser.parse_args(argv)
    step = "local settings"
    try:
        settings = Settings.load()
        if not (args.verify or args.configure or args.evidence):
            print("Local format checks passed. No network requests made.")
            return 0
        step = "Twilio account lookup"
        client = Client(
            settings.account, settings.token, http_client=TwilioHttpClient(timeout=12)
        )
        if not args.evidence:
            account = client.api.v2010.accounts(settings.account).fetch()
            if account.sid != settings.account or account.status != "active":
                raise CheckFailed("Select an active Twilio account.")
            if account.type != "Full":
                raise CheckFailed(
                    "ConversationRelay requires an upgraded Twilio account."
                )
        step = "Twilio number lookup"
        number = owned_number(client, settings)
        if args.evidence:
            if not bound(number, settings):
                raise CheckFailed("Webhook does not match this deployment.")
            step = "Twilio call lookup"
            evidence(client, number)
            return 0
        step = "synthetic HTTPS/WSS probe"
        probe(settings)
        if args.configure:
            step = "number update or readback (check Console before retrying)"
            configure(client, settings)
        elif not bound(number, settings):
            raise CheckFailed(
                "POST webhook mismatch. Use --configure only on a spare number."
            )
        print("Inbound webhook matches this deployment.")
        return 0
    except CheckFailed as exc:
        print(str(exc), file=sys.stderr)
    except TwilioRestException as exc:
        print(
            f"Twilio rejected {step} (HTTP {exc.status}, error {exc.code}).",
            file=sys.stderr,
        )
    except Exception as exc:  # noqa: BLE001 — redact all errors at the CLI boundary
        # Network exceptions may contain credentials, full request URLs or TwiML.
        print(f"Failed during {step} ({type(exc).__name__}).", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
