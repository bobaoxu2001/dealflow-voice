"""Session-scoped CRM and voice state machine, with one atomic transaction per turn."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import pipeline
from .intents import classify

WELCOME = "DealFlow here. Try this sample pipeline. Ask which deal is slipping, or say Atlas, Beacon, or Cedar."
HELP = "Ask about Atlas, Beacon, or Cedar. Try, what if legal clears? Or, put Atlas on hold. I'll ask before saving."
DRAFT_SECONDS = 90
NAMES = r"atlas|beacon|cedar"
FIELD = {"next_step": "next step", "stage": "stage"}
STAGES = "discovery|proposal|negotiation|on hold"
TARGET = (
    rf"(?:(?:the )?(?:{NAMES})(?: deal)?|it|this|that|the deal|this deal|that deal)"
)
WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
REDIRECT = "Try, put Atlas on hold, or, set the next step to call legal on Friday."
YES = {
    "yes",
    "yes please",
    "sure",
    "ok",
    "okay",
    "yep",
    "yeah",
    "go ahead",
    "do it",
    "save",
    "save it",
    "confirm",
    "approved",
    "approve",
}
CANCEL = re.compile(
    r"(?:no|nope|stop|cancel|discard|never ?mind|scratch that|forget it|don't|do not|hold on|wait)\b"
)
PRIVATE = re.compile(
    r"@|https?://|www\.|\d{4}|(?:\d[\s().+\-]*){5}|\b(?:password|passcode|secret|credit card|social security)\b",
    re.IGNORECASE,
)
# Only these generic words can survive into a telephone session's next step.
# This deliberately excludes people's names, arbitrary dictation and contact details.
PHONE_VOCABULARY = """
call contact email ask text send schedule book arrange meet check confirm discuss follow up
reach out request review get prepare share update set collect negotiate sign send chase
a an the to about at for in with and of by next on this back our their revised new final
legal finance team champion customer client buyer budget technical sponsor liability cap
contract redlines approval review date pilot start close closing meeting decision plan
demo proposal quote pricing terms security procurement counsel manager sales support
monday tuesday wednesday thursday friday saturday sunday tomorrow today morning afternoon
evening week month again later
"""
PHONE_WORDS = frozenset(PHONE_VOCABULARY.split())


def _fresh() -> dict:
    return {
        "reply": WELCOME,
        "selected": "atlas",
        "deals": pipeline.seed(),
        "pending": None,
        "events": [{"kind": "ready", "detail": "Sample pipeline loaded"}],
        "turns": [],
        "scenario": None,
        "intent": "greet",
        "_guard": None,
        "_last": None,
        "_needs_target": False,
    }


def _deal(s: dict, key: str | None = None) -> dict:
    return next(d for d in s["deals"] if d["id"] == (key or s["selected"]))


def _event(s: dict, kind: str, detail: str) -> None:
    s["events"] = (s["events"] + [{"kind": kind, "detail": detail}])[-32:]


def _disarm(s: dict, reason: str = "") -> None:
    if s["pending"] and reason:
        _event(s, "discarded", reason)
    s["pending"] = s["_guard"] = None


def _draft(s: dict, field: str, value: str, *, undo: bool = False) -> tuple[str, str]:
    """Read back a single field. The draft holds no authorization by itself."""
    deal = _deal(s)
    replaced = bool(s["pending"])
    _disarm(s, "Replaced the previous draft")
    s["scenario"] = None
    name = deal["name"]
    s["_needs_target"] = False
    if value.lower() == deal[field].lower():
        return (
            "unchanged",
            f"{name}'s {FIELD[field]} is already {deal[field]}. Nothing to save.",
        )
    phrase = f"Confirm {name}"
    s["pending"] = {
        "deal": deal["id"],
        "field": field,
        "before": deal[field],
        "after": value,
        "phrase": phrase,
    }
    s["_guard"] = {
        "version": deal["version"],
        "until": time.time() + DRAFT_SECONDS,
        "undo": undo,
    }
    label = "Undo" if undo else "Replacement" if replaced else "Draft"
    _event(s, "draft", f"{label} · {name} · {FIELD[field]} → {value}")
    return ("undo" if undo else "proposal"), _readback(s)


def _readback(s: dict) -> str:
    p = s["pending"]
    name = _deal(s)["name"]
    field = FIELD[p["field"]]
    action = "Restore" if s["_guard"]["undo"] else "Change"
    return (
        f"{action} {name}'s {field} from {p['before']} to {p['after']}? "
        f"Say {p['phrase']} or press one. Two cancels."
    )


def _confirm(s: dict, phrase: str) -> tuple[str, str]:
    """Only exact speech or a distinct keypad event reaches the commit below."""
    p, guard = s["pending"], s["_guard"]
    if not p:
        return "blocked", "There's no active draft. Nothing changed."
    if phrase not in {"1", p["phrase"].lower()}:
        _disarm(s, "Confirmation did not match")
        return "blocked", "That didn't match. I discarded the draft. Nothing saved."
    deal = _deal(s)
    field = p["field"]
    if (
        deal["id"] != p["deal"]
        or deal["version"] != guard["version"]
        or deal[field] != p["before"]
        or time.time() >= guard["until"]
    ):
        _disarm(s, "Stale or expired draft")
        return "blocked", "That draft is out of date. Ask for the change again."
    deal[field] = p["after"]
    deal["version"] += 1
    _disarm(s)
    verb = "Restored" if guard["undo"] else "Saved"
    receipt = f"{verb} {deal['name']}'s {FIELD[field]} to {deal[field]}."
    _event(
        s,
        "restored" if guard["undo"] else "saved",
        f"{receipt} Version {deal['version']}",
    )
    s["_last"] = dict(
        **p, receipt=receipt, version=deal["version"], undoable=not guard["undo"]
    )
    return "confirm", receipt + (
        " Say undo to reverse it." if not guard["undo"] else ""
    )


def _undo(s: dict, target: str | None) -> tuple[str, str]:
    if s["pending"]:
        _disarm(s, "Draft cancelled")
        return "cancel", "Discarded the draft. Your saved records haven't changed."
    last = s["_last"]
    if not last or not last["undoable"] or (target and last["deal"] != target):
        return (
            "blocked",
            "I can only undo the last save in this session. No matching save.",
        )
    if not target and (s["selected"] != last["deal"] or s.get("_needs_target")):
        return (
            "clarify",
            f"The last save was on {last['deal'].title()}. To undo it, say undo {last['deal'].title()}.",
        )
    deal = _deal(s, last["deal"])
    if deal["version"] != last["version"] or deal[last["field"]] != last["after"]:
        return "blocked", "That record changed since your save. I can't undo it safely."
    s["selected"] = deal["id"]
    return _draft(s, last["field"], last["before"], undo=True)


def _normalize(text: str) -> str:
    return " ".join(
        text.lower().replace("’", "'").strip(" \n\t.!?").replace(",", " ").split()
    )


def _step(value: str, phone: bool) -> str | None:
    # More than one action, a condition or a self-correction requires a fresh
    # instruction. Never treat another command as the contents of a CRM field.
    if (
        len(re.findall(rf"\b(?:{WEEKDAY}|today|tomorrow)\b", value)) > 1
        or re.search(
            r"\b(and|then|or|if|unless|until|when|once|possibly|maybe|instead|"
            r"actually|no|nor|nothing|none|without|dont|cannot|never|not|\w+n't|"
            r"delete|ignore|cancel|undo|revert|password|secret|stage|status|press)\b",
            value,
        )
        or any(word not in PHONE_WORDS for word in re.findall(r"\bfor ([a-z]+)", value))
    ):
        return None
    if (
        len(value) > 88
        or not re.fullmatch(r"[a-z][a-z '\-]{2,87}", value)
        or re.match(r"(?:for|on|to|as|is|from|and|or|at|with)\b", value)
        or re.search(
            rf"\b({NAMES})\b",
            value,
        )
        or (phone and not set(value.split()).issubset(PHONE_WORDS))
    ):
        return None
    value = re.sub(rf"\b{WEEKDAY}\b", lambda m: m[0].title(), value)
    return value[0].upper() + value[1:]


def _parse_change(text: str, phone: bool) -> tuple[str, str] | None:
    """Closed grammar for stage changes. Never infer a write from an ML prediction."""
    text = re.sub(
        r"^(?:(?:actually|instead|please|i want to|i would like to|i'd like to|let's|can we|could we|can you|could you|for (?:"
        + NAMES
        + r")) )+",
        "",
        text,
    )
    text = re.sub(r"(?: (?:please|instead))+$", "", text)
    if re.fullmatch(
        rf"(?:put|place|move|set) {TARGET} (?:to |back )?on hold|(?:pause|hold) {TARGET}",
        text,
    ):
        return "stage", "On Hold"
    stage = re.fullmatch(
        rf"(?:set|move|change|update|mark) (?:(?:{TARGET})(?:'s)? )?"
        rf"(?:(?:the )?(?:stage|status) (?:(?:of|for) (?:{NAMES}) )?)?(?:to |as |in )?({STAGES})",
        text,
    )
    if stage:
        return "stage", stage[1].title()
    step = re.fullmatch(
        rf"(?:set|make|update|change|replace|add|log|save) (?:(?:{TARGET})(?:'s)? )?"
        rf"(?:(?:the|my|our|a) )?(?:next step|follow[ -]?up|next action)"
        rf"(?: (?:for|on) (?:{NAMES}))? (?:to |as |is )?(.+)",
        text,
    )
    if step:
        return "next_step", _step(step[1], phone) or ""
    return None


def _unknown_target(text: str) -> bool:
    """Detect an unsupported account in common spoken lookup slots.

    A low-confidence entity must not silently fall back to the last CRM tab.
    The real account names and generic query topics are intentionally separate.
    """
    target = (
        re.fullmatch(
            r"(?:tell me about|what about|how about|open|look up|pull up|switch to|show me|"
            r"what(?: is|'s) the (?:status|stage|score|risk|next step|amount|value) (?:of|for|on)) "
            r"(?:the (?:company|account|deal) )?(.+)",
            text,
        )
        or re.fullmatch(
            r"(?:what stage is|how is|how's|why is|what is|what's|how much is|does|is) "
            r"(.+?) (?:in|at|doing|slipping|worth|at risk|risky|in trouble|have .+)",
            text,
        )
        or re.fullmatch(
            r"(?:what(?: is|'s) |tell me )?([a-z]+)'s (?:stage|score|risk|status|next step|amount|value)",
            text,
        )
    )
    if not target:
        return False
    first = target[1].split()[0]
    return not re.fullmatch(
        rf"{NAMES}|the|that|this|a|an|all|our|my|your|me|it|we|they|you|which|what|"
        r"deal|deals|pipeline|accounts|opportunities|details|proof|evidence|sources|why|"
        r"more|everything|risk|risks|legal|contract|champion|budget|technical|finance|"
        r"sponsor|pilot|close|closing|timing|stage|score|history|blockers|next|other",
        first,
    )


def _query(s: dict, text: str, names: list[str]) -> tuple[str, str]:
    deal = _deal(s)
    if not names and _unknown_target(text):
        s["_needs_target"] = True
        s["scenario"] = None
        return "unknown", "I have Atlas, Beacon, and Cedar. Which one?"
    if re.search(r"\b(if|suppose|imagine|without|simulate|assuming)\b", text):
        if len(names) > 1:
            s["scenario"] = None
            s["_needs_target"] = True
            return "clarify", "Let's try one deal at a time. Which one?"
        # "Pilot date" should not accidentally match the close-date signal.
        if "pilot" in text:
            text = re.sub(r"\bpilot (?:start )?date\b", "pilot", text)
        if not names and not pipeline.mentioned(deal, text):
            matches = [d for d in s["deals"] if pipeline.mentioned(d, text)]
            if len(matches) == 1:
                deal = matches[0]
                s["selected"] = deal["id"]
        scenario, reply = pipeline.simulate(deal, text, s["deals"])
        s["scenario"] = scenario
        if scenario:
            _event(
                s,
                "scenario",
                f"{deal['name']} · {deal['score']} → {scenario['score']} · no write",
            )
        return "scenario", reply
    if re.fullmatch(r"(?:hello|hi|hey|hi there|good morning|good afternoon)", text):
        return "greet", WELCOME
    if re.fullmatch(r"(?:thank you|thanks|thanks a lot|great|perfect)", text):
        return "acknowledge", "You're welcome. Want to check another deal?"
    intent, _ = classify(text)
    if text in YES and s["intent"] == "priority":
        intent = "evidence"
    elif len(names) > 1 or re.search(
        r"\b(?:compare|versus|vs|safer|riskier|safest|other two|all deals|another deal|list of deals|anyone else|most valuable|biggest deal|largest deal|worth the most)\b",
        text,
    ):
        intent = "compare"
    elif re.search(rf"\b(stage|{STAGES})\b", text) and not re.search(
        r"\b(why|history|changed|change)\b", text
    ):
        intent = "stage"
    elif re.search(r"\b(recommend\w*|advice|suggest\w*)\b", text):
        intent = "advice"
    elif re.search(
        r"\b(evidence|proof|blockers?|explain|sources?)\b", text
    ) and not re.search(r"\b(should|suggest|recommend)\b", text):
        intent = "evidence"
    elif text in names or (names and intent == "unknown"):
        intent = "summary"
    elif (
        s["scenario"]
        and re.search(r"\b(left|remaining|still blocking|remains?)\b", text)
        or pipeline.mentioned(deal, text)
        and intent in ("unknown", "summary", "evidence")
    ):
        intent = "evidence"
    if intent == "history":
        return intent, s["_last"]["receipt"] if s[
            "_last"
        ] else "No changes saved in this session."
    if intent == "help":
        return intent, HELP
    if intent == "unknown":
        return intent, "I missed that. Ask which deal is slipping, or say help."
    if intent == "compare":
        choices = [_deal(s, key) for key in names] if len(names) > 1 else s["deals"]
        _event(s, "read", "Compared deals")
        return intent, pipeline.compare(choices, s["selected"], s["scenario"], text)
    if intent == "priority" and s["scenario"]:
        return "compare", pipeline.compare(
            s["deals"], s["selected"], s["scenario"], text
        )
    if intent == "priority":
        deal = max(s["deals"], key=lambda d: d["score"])
        s["selected"] = deal["id"]
        s["scenario"] = None
    _event(s, "read", f"{deal['name']} · {intent.replace('_', ' ')}")
    return intent, pipeline.answer(intent, deal, text, s["scenario"])


def _route(s: dict, raw: str, phone: bool) -> tuple[str, str]:
    if len(raw) > 350 or PRIVATE.search(raw):
        _disarm(s, "Input rejected")
        return (
            "blocked",
            "Please keep it short and leave out private details. Nothing saved.",
        )
    text = _normalize(raw)
    names = list(dict.fromkeys(re.findall(rf"\b({NAMES})\b", text)))
    # Keypad digits arrive as exact strings. The phone adapter separates speech and DTMF.
    if raw == "2" or text in {"two", "press two", "number two"} or CANCEL.match(text):
        _disarm(s, "Caller cancelled")
        s["scenario"] = None
        return "cancel", "Cancelled. Nothing changed."
    if raw == "1" or (re.fullmatch(r"confirm [a-z]+", text) and "?" not in raw):
        return _confirm(s, "1" if raw == "1" else text)
    if text in {"1", "one", "won", "press one", "number one"}:
        # Only a physical key (raw == "1" above) bypasses the spoken phrase.
        text = "yes"
    if s["pending"] and re.fullmatch(
        r"repeat|say that again|repeat that|read that back|again|"
        r"(?:read|repeat)(?: me| back)? (?:the |my )?(?:draft|change|update)|"
        r"what(?: is|'s) (?:pending|the draft)|what did you draft",
        text,
    ):
        return "readback", _readback(s)
    if text in {"repeat", "say that again", "repeat that", "read that back", "again"}:
        return s["intent"], s["reply"]
    if text in YES and (s["pending"] or s["intent"] != "priority"):
        if s["pending"]:
            return (
                "clarify",
                f"Nothing saved yet. Say {s['pending']['phrase']} or press one.",
            )
        return "blocked", "There's no active draft. Say help for examples."
    if re.fullmatch(
        rf"(?:please )?(?:undo|revert|roll back)(?: (?:that|it|(?:the )?last (?:change|save|update)|{NAMES}))?",
        text,
    ):
        return _undo(s, names[0] if names else None)
    # A salesperson can correct one misheard weekday without re-dictating
    # the task. This always replaces the draft and requires a fresh readback.
    pending = s["pending"]
    correction = re.fullmatch(
        rf"(?:actually )?(?:make|change) (?:that|it) (?:to )?({WEEKDAY})(?: instead)?",
        text,
    )
    if (
        correction
        and pending
        and pending["field"] == "next_step"
        and not s["_guard"]["undo"]
    ):
        weekdays = list(re.finditer(rf"\b{WEEKDAY}\b", pending["after"], re.IGNORECASE))
        if len(weekdays) == 1:
            revised = re.sub(rf"\b{WEEKDAY}\b", correction[1], pending["after"].lower())
            step = _step(revised, phone)
            if step:
                return _draft(s, "next_step", step)
    change = _parse_change(text, phone)
    if change and not names and s.get("_needs_target"):
        _disarm(s, "Ambiguous account")
        return "clarify", "Which deal? Include its name, like put Atlas on hold."
    if change and len(names) < 2:
        if not change[1]:
            _disarm(s, "Next step rejected")
            return (
                "blocked",
                "Try a short next step without names or numbers. For example, call legal on Friday.",
            )
        if names:
            s["selected"] = names[0]
        return _draft(s, *change)

    # An unrelated turn supersedes an armed draft. A delayed confirmation must fail.
    had_draft = bool(s["pending"])
    _disarm(s, "New request before confirmation")
    if re.search(
        r"\b(put|move|set|update|delete|write|save|undo|change|mark|pause|edit|confirm)\b",
        text,
    ) and not re.match(
        r"^(?:what|how|which|why|when|where|did|was|is|has|show|read|who|tell me)\b",
        text,
    ):
        if not names and re.search(r"\b(?:put|move|place|hold|pause|for) [a-z]+", text):
            s["_needs_target"] = True
        return "blocked", "No change. " + REDIRECT
    # Resolve common speech recognition homophones on queries only. A draft
    # or confirmation never uses fuzzy name matching, even on a telephone.
    original = text
    text = re.sub(r"\b(?:seed her|see der|seeder|ceder|cedars)\b", "cedar", text)
    text = re.sub(r"\b(?:bee con|bee can|beckon)\b", "beacon", text)
    text = re.sub(r"\b(?:at last|at lass|at less)\b", "atlas", text)
    names = list(dict.fromkeys(re.findall(rf"\b({NAMES})\b", text)))
    if (
        len(names) == 1
        and names[0] != s["selected"]
        and re.search(r"\b(compare|versus|vs|riskier|safer)\b", text)
    ):
        names.insert(0, s["selected"])
    if len(names) == 1 and names[0] != s["selected"]:
        s["scenario"] = None
        s["selected"] = names[0]
    intent, reply = _query(s, text, names)
    # A comparison or phonetic guess is safe to inspect. It must not establish
    # which account "it" refers to, even if the caller repeats the command.
    if (
        text != original
        or intent == "compare"
        or (
            intent == "scenario"
            and (not s["scenario"] or sum(d["name"] in reply for d in s["deals"]) > 1)
        )
        or (intent == "unknown" and re.fullmatch(r"[a-z]+", text))
    ):
        s["_needs_target"] = True
    elif len(names) == 1 or intent == "priority":
        s["_needs_target"] = False
    return intent, ("Draft discarded. " if had_draft else "") + reply


class Engine:
    """One isolated, bounded CRM per session. BEGIN IMMEDIATE serializes writers across workers."""

    def __init__(self, db_path: str):
        self._lock = threading.Lock()
        self._path = db_path
        self._connection: sqlite3.Connection | None = None

    @property
    def _db(self) -> sqlite3.Connection:
        """Open on first operation under the engine lock, never on ASGI import."""
        if self._connection is None:
            db = sqlite3.connect(
                self._path, isolation_level=None, timeout=10, check_same_thread=False
            )
            try:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS voice_sessions "
                    "(sid TEXT PRIMARY KEY, state TEXT NOT NULL, touched REAL NOT NULL)"
                )
            except BaseException:
                db.close()
                raise
            self._connection = db
        return self._connection

    @contextmanager
    def _session(self, sid: str, *, create: bool = False, touch: bool = True):
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute(
                "SELECT state,touched FROM voice_sessions WHERE sid=?", (sid,)
            ).fetchone()
            if not row and not create:
                raise KeyError("Unknown session")
            s = json.loads(row[0]) if row else _fresh()
            if s["_guard"] and time.time() >= s["_guard"]["until"]:
                _disarm(s, "Draft expired")
                s.update(
                    intent="expired",
                    reply="That draft expired. Ask for the change again.",
                )
            yield s
            payload = json.dumps(s, separators=(",", ":"))
            if touch or not row or row[0] != payload:
                self._db.execute(
                    "INSERT OR REPLACE INTO voice_sessions VALUES(?, ?, ?)",
                    (sid, payload, time.time() if touch or not row else row[1]),
                )

    @staticmethod
    def _public(s: dict) -> dict:
        return {key: value for key, value in s.items() if not key.startswith("_")}

    def start(self, sid: str) -> dict:
        with self._session(sid, create=True) as s:
            return self._public(s)

    def turn(self, sid: str, text: str) -> dict:
        with self._session(sid) as s:
            phone = sid.startswith("call_")
            s["intent"], s["reply"] = _route(s, text, phone)
            # Never retain phone transcripts, including unrecognized speech.
            if not phone:
                user = "[omitted]" if len(text) > 350 or PRIVATE.search(text) else text
                s["turns"] = (s["turns"] + [{"user": user, "agent": s["reply"]}])[-20:]
            return self._public(s)

    def interrupt(self, sid: str) -> dict:
        with self._session(sid) as s:
            pending = bool(s["pending"])
            _disarm(s)
            detail = "Interrupted. Draft discarded." if pending else "Interrupted."
            _event(s, "interrupt", detail)
            s.update(
                intent="interrupt",
                reply="Draft discarded. I'm listening."
                if pending
                else "I'm listening.",
            )
            return self._public(s)

    def snapshot(self, sid: str) -> dict:
        with self._session(sid, touch=False) as s:
            return self._public(s)

    def delete(self, sid: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM voice_sessions WHERE sid=?", (sid,))

    def purge(self, seconds: float) -> int:
        with self._lock, self._db:
            return self._db.execute(
                "DELETE FROM voice_sessions WHERE touched <= ?",
                (time.time() - seconds,),
            ).rowcount

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None
