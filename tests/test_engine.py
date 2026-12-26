"""End-to-end conversation tests, using the same SQLite CRM as the phone adapter."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from scripts.evaluate import EVALUATION
from voice import engine as module
from voice.engine import Engine
from voice.intents import TRAINING, classify


@pytest.fixture
def engine(tmp_path):
    instance = Engine(str(tmp_path / "crm.sqlite"))
    instance.start("web")
    yield instance
    instance.close()


def test_query_evidence_what_if_correct_confirm_and_undo(engine):
    def ask(text):
        return engine.turn("web", text)

    initial = engine.snapshot("web")
    for deal in initial["deals"]:
        assert deal["score"] == sum(s["points"] for s in deal["signals"])
    priority = ask("Which deal is slipping?")
    assert priority["intent"] == "priority"
    assert "$180,000" in priority["reply"]
    assert priority["selected"] == "atlas"
    evidence = ask("Show me the evidence.")
    for s in initial["deals"][0]["signals"]:
        assert s["source"] in evidence["reply"]
        assert str(s["points"]) in evidence["reply"]
    scenario = ask("What if legal clears?")
    assert scenario["scenario"] == {"score": 52, "removed": "Legal review"}
    assert scenario["deals"] == initial["deals"]
    assert "Beacon becomes the top risk at 54" in scenario["reply"]
    comparison = ask("How does that compare with Beacon?")
    assert "Beacon at 54, Atlas at 52" in comparison["reply"]
    assert comparison["deals"] == initial["deals"]
    assert "champion" in ask("What's left?")["reply"]
    assert "champion" in ask("What should I do next?")["reply"]
    draft = ask("Put Atlas on hold")
    assert draft["scenario"] is None
    assert draft["pending"] == {
        "deal": "atlas",
        "field": "stage",
        "before": "Negotiation",
        "after": "On Hold",
        "phrase": "Confirm Atlas",
    }
    corrected = ask("Actually, set the next step to call legal on Friday.")
    assert corrected["pending"]["field"] == "next_step"
    assert corrected["pending"]["after"] == "Call legal on Friday"
    assert corrected["deals"] == initial["deals"]
    assert ask("yes")["deals"] == initial["deals"]
    saved = ask("Confirm Atlas.")
    assert saved["pending"] is None
    assert saved["deals"][0] == {
        **initial["deals"][0],
        "next_step": "Call legal on Friday",
        "version": 2,
    }
    assert "Call legal on Friday" in ask("Read back my next step")["reply"]
    assert "Call legal on Friday" in ask("What did you save?")["reply"]
    assert ask("Confirm Atlas")["deals"] == saved["deals"]
    undo = ask("Undo that")
    assert undo["pending"]["after"] == initial["deals"][0]["next_step"]
    assert undo["deals"] == saved["deals"]
    restored = ask("Confirm Atlas")
    assert restored["deals"][0] == {**initial["deals"][0], "version": 3}
    assert ask("Undo that")["pending"] is None
    assert not any(key.startswith("_") for key in restored)


@pytest.mark.parametrize(
    ("account", "utterance", "score"),
    [
        ("Atlas", "What if the champion replies?", 54),
        ("Atlas", "What happens if we fix the close date?", 58),
        ("Beacon", "What if budget clears?", 22),
        ("Beacon", "What if we get a technical sponsor?", 32),
        ("Cedar", "What if pilot timing clears?", 0),
    ],
)
def test_signal_math(engine, account, utterance, score):
    state = engine.turn("web", f"Tell me about {account}")
    assert state["selected"] == account.lower()
    assert state["intent"] == "summary"
    result = engine.turn("web", utterance)
    assert result["scenario"]["score"] == score
    assert result["deals"] == state["deals"]
    assert result["pending"] is None


def test_counterfactuals_do_not_stack_or_mix_accounts(engine):
    engine.turn("web", "What if legal clears?")
    assert (
        engine.turn("web", "What if the champion replies?")["scenario"]["score"] == 54
    )
    assert (
        engine.turn("web", "What if both legal and the champion are resolved?")[
            "scenario"
        ]
        is None
    )
    assert engine.turn("web", "What if legal fails?")["scenario"] is None
    engine.turn("web", "What if legal clears?")
    assert engine.turn("web", "Tell me about Cedar")["scenario"] is None
    assert engine.turn("web", "What if Cedar gets legal approval?")["scenario"] is None
    compare = engine.turn("web", "Compare Atlas and Beacon")
    assert "$276,000" in compare["reply"] and "Cedar" not in compare["reply"]


@pytest.mark.parametrize(
    "ambiguous",
    [
        "yes",
        "okay",
        "confirm",
        "sure",
        "go ahead",
        "one",
        "1.",
        "Confirm Cedar",
        "don't confirm Atlas",
        "I said confirm Atlas",
        "confirm Atlas then delete it",
        "Confirm at last",
        "Confirm Atlas?",
        "wait",
        "2",
        "cancel",
        "What is the next step?",
        "Actually put it on hold and confirm Atlas",
        "I am not saying confirm Atlas",
        "move Atlas and Beacon to negotiation",
        "Switch to Cedar",
    ],
)
def test_confirmation_rejects_ambiguous_or_other_turns(engine, ambiguous):
    before = engine.turn("web", "Put Atlas on hold")["deals"]
    state = engine.turn("web", ambiguous)
    assert state["deals"] == before
    if not state["pending"]:
        assert engine.turn("web", "Confirm Atlas")["deals"] == before


@pytest.mark.parametrize(
    ("variant", "name"),
    [
        ("seed her", "cedar"),
        ("see der", "cedar"),
        ("at last", "atlas"),
        ("bee con", "beacon"),
    ],
)
def test_recognition_aliases_are_read_only(engine, variant, name):
    state = engine.turn("web", f"Tell me about {variant}")
    assert state["selected"] == name
    assert engine.turn("web", f"Put {variant} on hold")["pending"] is None
    before = engine.turn("web", f"Put {name} on hold")
    assert before["pending"]
    assert engine.turn("web", f"Confirm {variant}")["deals"] == before["deals"]


def test_one_word_correction_requires_new_readback(engine):
    sid = "call_sample"
    initial = engine.start(sid)
    draft = engine.turn(
        sid, "Can you please set the next step for Atlas to call legal on Friday?"
    )
    assert draft["pending"]["after"] == "Call legal on Friday"
    assert (
        engine.turn(sid, "Actually make that Monday")["pending"]["after"]
        == "Call legal on Monday"
    )
    assert engine.turn(sid, "yes")["deals"] == initial["deals"]
    readback = engine.turn(sid, "Read me the draft")
    assert "Monday" in readback["reply"] and "Friday" not in readback["reply"]
    assert (
        engine.turn(sid, "Confirm Atlas")["deals"][0]["next_step"]
        == "Call legal on Monday"
    )


def test_unknown_and_ambiguous_targets_never_arm_a_change(engine):
    assert engine.turn("web", "Tell me about Acme")["intent"] == "unknown"
    assert not engine.turn("web", "Put Acme on hold")["pending"]
    assert not engine.turn("web", "Move Atlas to closed won")["pending"]
    assert not engine.turn("web", "Set the next step for Acme to call legal")["pending"]
    engine.turn("web", "Compare Atlas and Beacon")
    assert not engine.turn("web", "Put it on hold")["pending"]
    state = engine.turn("web", "Could we put the Beacon deal on hold?")
    assert state["pending"]["deal"] == "beacon"


def test_actual_keypad_cancel_confirm_undo_and_barge_in(engine):
    sid = "call_synthetic"
    initial = engine.start(sid)
    engine.turn(sid, "Put Beacon on hold")
    assert engine.interrupt(sid)["pending"] is None
    assert engine.turn(sid, "1")["deals"] == initial["deals"]
    engine.turn(sid, "Put Beacon on hold")
    assert engine.turn(sid, "2")["pending"] is None
    assert engine.turn(sid, "1")["deals"] == initial["deals"]
    engine.turn(sid, "Put Beacon on hold")
    saved = engine.turn(sid, "1")
    assert saved["deals"][1]["stage"] == "On Hold"
    assert saved["deals"][1]["version"] == 2
    assert engine.turn(sid, "1")["deals"] == saved["deals"]
    assert engine.turn(sid, "undo")["pending"]["deal"] == "beacon"
    assert engine.turn(sid, "1")["deals"][1]["stage"] == "Proposal"
    assert engine.snapshot("web")["deals"] == initial["deals"]


def test_no_free_text_transcripts_in_call_session(engine):
    sid = "call_synthetic"
    engine.start(sid)
    for phrase in (
        "My name is Clarence",
        "set the next step to call Clarence",
        "set the next step to call 212 555 0100",
        "set the next step to email user@example.org",
        "set the next step to <break time='2s'/>",
        "set the next step to call legal on Friday",
    ):
        engine.turn(sid, phrase)
    state = engine.turn(sid, "Confirm Atlas")
    assert state["turns"] == []
    assert state["deals"][0]["next_step"] == "Call legal on Friday"
    data = engine._db.execute(
        "SELECT state FROM voice_sessions WHERE sid=?", (sid,)
    ).fetchone()[0]
    for token in ("Clarence", "212", "user@", "break time"):
        assert token.lower() not in data.lower()


def test_expiration_including_snapshot_and_epoch_sweep(engine, monkeypatch):
    now = module.time.time()
    monkeypatch.setattr(module.time, "time", lambda: now)
    initial = engine.turn("web", "Put Atlas on hold")
    now += module.DRAFT_SECONDS
    assert engine.snapshot("web")["pending"] is None
    assert engine.turn("web", "Confirm Atlas")["deals"] == initial["deals"]
    now += 60
    engine.start("recent")
    engine.snapshot("web")
    assert engine.purge(45) == 1
    with pytest.raises(KeyError):
        engine.snapshot("web")
    assert engine.snapshot("recent")["selected"] == "atlas"
    engine.delete("recent")
    with pytest.raises(KeyError):
        engine.turn("recent", "hello")


def test_independent_sessions_and_duplicate_confirmation_race(engine, tmp_path):
    sid = "web"
    engine.turn(sid, "Move Cedar to negotiation")
    extra = Engine(str(tmp_path / "crm.sqlite"))
    try:
        assert extra.start(sid)["pending"]["phrase"] == "Confirm Cedar"
        with ThreadPoolExecutor(max_workers=2) as threads:
            states = list(
                threads.map(lambda x: x.turn(sid, "Confirm Cedar"), (engine, extra))
            )
        assert sorted(s["intent"] for s in states) == ["blocked", "confirm"]
        persisted = extra.snapshot(sid)
        assert persisted["deals"][2]["version"] == 2
        assert sum(e["kind"] == "saved" for e in persisted["events"]) == 1
    finally:
        extra.close()


def test_external_version_change_rejects_old_readback(engine, tmp_path):
    engine.turn("web", "Put Atlas on hold")
    with sqlite3.connect(tmp_path / "crm.sqlite") as other:
        s = json.loads(
            other.execute(
                "SELECT state FROM voice_sessions WHERE sid='web'"
            ).fetchone()[0]
        )
        s["deals"][0]["version"] += 1
        other.execute(
            "UPDATE voice_sessions SET state=? WHERE sid='web'", (json.dumps(s),)
        )
    result = engine.turn("web", "Confirm Atlas")
    assert result["intent"] == "blocked"
    assert result["pending"] is None
    assert result["deals"][0]["stage"] == "Negotiation"


def test_query_model_on_held_out_phrases():
    training = {text for lines in TRAINING.values() for text in lines}
    cases = [(text, label) for label, lines in EVALUATION.items() for text in lines]
    assert not any(text.lower().strip("?") in training for text, _ in cases)
    misses = [
        (text, label, classify(text)[0])
        for text, label in cases
        if classify(text)[0] != label
    ]
    assert 1 - len(misses) / len(cases) >= 0.80, misses


@pytest.mark.parametrize(
    "text",
    [
        "What if I don't want the draft?",
        "What about the Beacon draft?",
        "What's the plan if we cancel the draft?",
        "Don't confirm Atlas",
        "Wait, that's not what I meant",
        "Con firm Atlas",
        "Confirm at last",
        "Confirm A.",
        "Confirm Atlas if legal clears",
        "Confirm Atlas, no, cancel",
        "Actually make that Acme",
    ],
)
def test_question_or_misrecognition_disarms_old_confirmation(engine, text):
    sid = "call_guard"
    initial = engine.start(sid)
    assert engine.turn(sid, "Put Atlas on hold")["pending"]
    assert not engine.turn(sid, text)["pending"]
    assert engine.turn(sid, "Confirm Atlas")["deals"] == initial["deals"]
    assert engine.turn(sid, "1")["deals"] == initial["deals"]


@pytest.mark.parametrize(
    "text",
    [
        "What stage is Acme in?",
        "Tell me about Smith and Sons",
        "Does Acme have any legal risk?",
        "How is Acme doing?",
        "What's Nimbus worth?",
        "How much is Nimbus worth?",
        "What is the status of North Shore?",
        "Put Acme on hold",
        "Tell me about seed her",
        "Compare Atlas and Beacon",
        "What if legal clears?",  # Answer names both Atlas and Beacon.
    ],
)
def test_ambiguous_context_stays_ambiguous_until_explicit_selection(engine, text):
    engine.turn("web", text)
    for _ in range(2):
        assert not engine.turn("web", "Put it on hold")["pending"]
    assert not engine.turn("web", "Confirm Atlas")["pending"]
    assert all(d["version"] == 1 for d in engine.snapshot("web")["deals"])
    engine.turn("web", "Tell me about Cedar")
    assert engine.turn("web", "Put it on hold")["pending"]["deal"] == "cedar"


@pytest.mark.parametrize(
    "text",
    [
        "What if legal says no?",
        "What if the champion goes silent?",
        "What if legal isn't approved?",
        "What if we don't get a sponsor?",
        "What if we lose budget?",
        "What if we fail to get a pilot date?",
        "What if the pilot is delayed?",
        "What if legal approval is revoked?",
        "What if we get no reply?",
        "What if the deadline slips again?",
        "What if legal clears and the budget is approved?",
        "What if legal is still reviewing the deal?",
        "What if we put Atlas on hold?",
    ],
)
def test_negative_or_compound_premise_cannot_reduce_risk(engine, text):
    initial = engine.snapshot("web")
    engine.turn("web", "What if legal clears?")
    result = engine.turn("web", text)
    assert not result["scenario"]
    assert not result["pending"]
    assert result["deals"] == initial["deals"]


@pytest.mark.parametrize(
    "value",
    [
        "call legal or finance",
        "call legal if budget clears",
        "call legal and confirm",
        "call legal on Friday no Monday",
        "call legal on Friday and update stage",
        "call legal for Acme",
        "call legal tomorrow Monday",
        "no action",
        "call legal unless the contract arrives",
    ],
)
def test_compound_or_conditional_replacement_cannot_arm_or_resurrect_old_draft(
    engine, value
):
    for sid in ("web", "call_guard"):
        initial = engine.start(sid)
        engine.turn(sid, "Put Atlas on hold")
        assert not engine.turn(sid, f"Set next step to {value}")["pending"]
        assert engine.turn(sid, "Confirm Atlas")["deals"] == initial["deals"]


def test_undo_after_switch_requires_explicit_target(engine):
    engine.turn("web", "Put Atlas on hold")
    engine.turn("web", "Confirm Atlas")
    engine.turn("web", "Tell me about Cedar")
    assert not engine.turn("web", "Undo that")["pending"]
    assert engine.turn("web", "Undo Atlas")["pending"]["deal"] == "atlas"


def test_spoken_digits_are_not_keypad_events(engine):
    before = engine.turn("web", "Put Atlas on hold")
    for utterance in ("one", "one.", "won", "number one", "press one", "1."):
        assert engine.turn("web", utterance)["deals"] == before["deals"]
    assert engine.turn("web", "two")["pending"] is None
    assert engine.turn("web", "1")["deals"] == before["deals"]


def test_evaluation_reports_model_misses_and_in_memory_sample_count():
    from scripts.evaluate import evaluate

    report = evaluate(repeats=1)
    total = sum(map(len, EVALUATION.values()))
    result = report["read_intent"]
    assert result["correct"] + len(result["errors"]) == total
    assert report["warm_engine_turn"]["samples"] == total
    assert (
        report["warm_engine_turn"]["p95_ms"] >= report["warm_engine_turn"]["median_ms"]
    )
