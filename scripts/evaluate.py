"""Run a synthetic read-query benchmark. Set MODEL_DIR=.models to include MiniLM."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from time import perf_counter_ns

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from voice import semantic
from voice.engine import Engine
from voice.intents import TRAINING, classify

# Curated unseen paraphrases. This is a regression set for routing, not a
# population accuracy claim or a measurement of telephone transcription quality.
EVALUATION = {
    "summary": (
        "How are we doing on Beacon?",
        "Give me a brief summary for Atlas",
        "What's the status of Cedar?",
    ),
    "priority": (
        "Which deal looks vulnerable?",
        "Where should I focus this morning?",
        "What's my highest risk deal?",
    ),
    "evidence": (
        "Why would you say that?",
        "How did you get that number?",
        "Tell me what is blocking Cedar",
    ),
    "advice": (
        "What would you do about Beacon?",
        "Do you have a recommendation?",
        "How can I save this opportunity?",
    ),
    "history": (
        "What did I just save?",
        "Did that last change go through?",
        "Can I see my audit log?",
    ),
    "stage": (
        "Which stage is Beacon in?",
        "Is Cedar still in discovery?",
        "Read the sales stage for Atlas",
    ),
    "amount": (
        "What's Cedar worth?",
        "How much money is on the line?",
        "How big is Beacon?",
    ),
    "next_step": (
        "What's on file for the next step?",
        "Read out our next steps",
        "What's the next action for Atlas?",
    ),
    "compare": (
        "How does that compare with Cedar?",
        "Read out my whole pipeline",
        "What other deals are there?",
    ),
    "help": (
        "How do I use DealFlow?",
        "What kinds of commands can I say?",
        "Can you help me?",
    ),
    "unknown": ("weather tomorrow in Boston", "play a song", "Who was king of France?"),
}


def evaluate(repeats: int = 5) -> dict:
    """Score the model on isolated queries, then time warm, in-memory CRM turns."""
    if repeats < 1:
        raise ValueError("repeats must be positive")
    semantic.load()
    cases = [(text, label) for label, lines in EVALUATION.items() for text in lines]
    errors = []
    for text, label in cases:
        predicted, _ = classify(text)
        if predicted != label:
            errors.append({"query": text, "expected": label, "predicted": predicted})

    engine = Engine(":memory:")
    times_ms = []
    try:
        # Exclude startup, fresh database creation and the warm-up pass. Keep
        # routing, evidence lookup, SQLite transaction and state serialization.
        for run in range(repeats + 1):
            sid = f"call_eval_{run}"
            initial = engine.start(sid)
            for text, _ in cases:
                start = perf_counter_ns()
                result = engine.turn(sid, text)
                duration = perf_counter_ns() - start
                if result["pending"] or result["deals"] != initial["deals"]:
                    raise RuntimeError(f"Read query changed CRM state: {text!r}")
                if run:
                    times_ms.append(duration / 1_000_000)
    finally:
        engine.close()

    correct = len(cases) - len(errors)
    return {
        "model": semantic.model_name(),
        "training_examples": sum(map(len, TRAINING.values())),
        "read_intent": {
            "correct": correct,
            "total": len(cases),
            "accuracy": round(correct / len(cases), 4),
            "errors": errors,
        },
        "warm_engine_turn": {
            "samples": len(times_ms),
            "median_ms": round(statistics.median(times_ms), 3),
            "p95_ms": round(sorted(times_ms)[math.ceil(0.95 * len(times_ms)) - 1], 3),
        },
        "scope": (
            "Synthetic regression queries. Accuracy scores the classifier before rule-based routing. "
            "Timings measure the local engine with in-memory SQLite. Excludes network, "
            "Twilio, speech recognition and speech synthesis."
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repeats", type=int, default=5, help="timed passes through the query set"
    )
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    print(json.dumps(evaluate(args.repeats), indent=2))
