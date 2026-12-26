"""Fictional CRM records and factual answers for DealFlow Voice.

A score is the sum of documented review points. Removing a signal runs a
temporary what-if calculation. A stage change never closes a legal ticket.
"""

from __future__ import annotations

import re


def _signal(title: str, points: int, source: str, detail: str) -> dict:
    return {"title": title, "points": points, "source": source, "detail": detail}


def _deal(name: str, amount: int, stage: str, step: str, *signals: dict) -> dict:
    return {
        "id": name.lower(),
        "name": name,
        "amount": amount,
        "stage": stage,
        "next_step": step,
        "score": sum(s["points"] for s in signals),
        "signals": list(signals),
        "version": 1,
    }


def seed() -> list[dict]:
    return [
        _deal(
            "Atlas",
            180_000,
            "Negotiation",
            "Request a revised contract",
            _signal(
                "Legal review",
                30,
                "Contract note 41",
                "Legal still needs a liability cap.",
            ),
            _signal(
                "Silent champion",
                28,
                "Email log 12",
                "Our champion went quiet for 12 days.",
            ),
            _signal(
                "Close date slipped",
                24,
                "Deal history 8",
                "The close date slipped twice.",
            ),
        ),
        _deal(
            "Beacon",
            96_000,
            "Proposal",
            "Schedule a finance review",
            _signal(
                "Budget approval",
                32,
                "Finance note 17",
                "Finance hasn't approved the budget.",
            ),
            _signal(
                "No technical sponsor",
                22,
                "Meeting note 6",
                "There's no technical sponsor yet.",
            ),
        ),
        _deal(
            "Cedar",
            64_000,
            "Discovery",
            "Confirm the pilot date",
            _signal("Pilot timing", 21, "Pilot plan 3", "The pilot has no start date."),
        ),
    ]


# Keep the seller's options attached to actual evidence.
SIGNALS = {
    "Legal review": (
        r"legal|contract|liability|lawyer\w*|counsel|redlines?",
        "Ask legal which liability cap they'd accept.",
    ),
    "Silent champion": (
        r"champion|silent|silence|contact|reply|replies|email|respond\w*",
        "Call the champion and check if they still own the decision.",
    ),
    "Close date slipped": (
        r"close|closing|slip\w*|deadline|date|delay\w*",
        "Get the buyer to commit to a realistic close date.",
    ),
    "Budget approval": (
        r"budget|finance|funds|funding|cfo",
        "Ask finance for a budget decision date.",
    ),
    "No technical sponsor": (
        r"technical|sponsor\w*|engineer\w*",
        "Get an introduction to the technical sponsor.",
    ),
    "Pilot timing": (
        r"pilot|start|timing|date|schedule",
        "Agree on a pilot start date.",
    ),
}


RESOLVED = {
    "Legal review": "If legal clears",
    "Silent champion": "If the champion replies",
    "Close date slipped": "If the close date is back on track",
    "Budget approval": "If finance approves the budget",
    "No technical sponsor": "With a technical sponsor",
    "Pilot timing": "With a firm pilot date",
}


def mentioned(deal: dict, text: str) -> list[dict]:
    return [
        s
        for s in deal["signals"]
        if re.search(r"\b(?:" + SIGNALS[s["title"]][0] + r")\b", text)
    ]


def _remaining(deal: dict, scenario: dict | None) -> list[dict]:
    if not scenario:
        return deal["signals"]
    return [s for s in deal["signals"] if s["title"] != scenario["removed"]]


# The score only supports one evidence removal. A negative, deteriorating or
# ambiguous premise must not get a lower score because it contains "legal".
_ADVERSE = re.compile(
    r"\b(no|not|never|nothing|none|cannot|\w+n't|dont|doesnt|wont|cant|didnt|"
    r"worse|worsen\w*|fail\w*|den(?:y|ied|ies)|reject\w*|refus\w*|revoke\w*|"
    r"lose|loses|lost|cut|cuts|frozen|freeze\w*|stall\w*|stuck|quiet|"
    r"slips|slipping|delayed|delays|postpon\w*|goes silent|stays silent|"
    r"back(?:s)? out|falls? through|without (?:a |the )?(?:champion|sponsor|approval))\b"
)
_POSITIVE = re.compile(
    r"\b(clear\w*|approv(?:e|es|ed)|grant\w*|sign\w*|accept\w*|agree\w*|"
    r"reply|replies|respond\w*|returns?|(?:get|gets|comes?) back|back on track|"
    r"answer\w*|resolv\w*|remov\w*|address\w*|lift\w*|fix\w*|settle\w*|"
    r"unblock\w*|eliminat\w*|secur\w*|green light|lock\w*|set|confirm\w*|"
    r"(?:get|gets|find|gain|add|have) (?:a |the )?(?:technical |new )?sponsor|"
    r"without (?:the )?(?:legal|blocker|risk|delay|silent champion))\b"
)


def simulate(deal: dict, text: str, deals: list[dict]) -> tuple[dict | None, str]:
    signals = mentioned(deal, text)
    if not signals and re.search(r"\b(biggest|main|top|largest|first)\b", text):
        signals = deal["signals"][:1]
    if (
        len(signals) != 1
        or _ADVERSE.search(text)
        or not _POSITIVE.search(text)
        or re.search(r"\b(both|all|and|or|then|instead|hold)\b", text)
    ):
        options = ", or ".join(s["title"] for s in deal["signals"])
        return (
            None,
            f"I can remove one blocker at a time. For {deal['name']}, try {options}.",
        )
    signal = signals[0]
    scenario = {"removed": signal["title"], "score": deal["score"] - signal["points"]}
    remaining = _remaining(deal, scenario)
    effect = (
        f" {remaining[0]['detail']}"
        if remaining
        else " No listed blockers would remain."
    )
    # Explain when removing this signal would change the seller's first call.
    rival = max((d for d in deals if d["id"] != deal["id"]), key=lambda d: d["score"])
    if deal["score"] > rival["score"] > scenario["score"]:
        effect = f" {rival['name']} becomes the top risk at {rival['score']}."
    elif deal["score"] > rival["score"] == scenario["score"]:
        effect = f" That ties {rival['name']} for highest risk."
    reply = (
        f"{RESOLVED[signal['title']]}, {deal['name']} drops from {deal['score']} "
        f"to {scenario['score']}.{effect} Nothing saved."
    )
    return scenario, reply


def compare(deals: list[dict], selected: str, scenario: dict | None, text: str) -> str:
    if re.search(
        r"\b(worth|value|biggest|largest|amount|money|size|expensive|valuable)\b", text
    ):
        by_amount = sorted(deals, key=lambda d: d["amount"], reverse=True)
        amounts = ", ".join(f"{d['name']} at ${d['amount']:,}" for d in by_amount)
        return f"${sum(d['amount'] for d in deals):,} in total. By value, {amounts}."
    # Never mutate the CRM with a simulated value.
    projected = [
        dict(d, score=scenario["score"]) if scenario and d["id"] == selected else d
        for d in deals
    ]
    ranking = sorted(projected, key=lambda d: d["score"], reverse=True)
    total = sum(d["amount"] for d in ranking)
    scores = ", ".join(f"{d['name']} at {d['score']}" for d in ranking)
    if scenario and any(d["id"] == selected for d in deals):
        return (
            f"In that scenario, highest risk first, {scores}. The CRM hasn't changed."
        )
    return f"${total:,} in total. By risk, highest first, {scores}."


def answer(intent: str, deal: dict, text: str, scenario: dict | None) -> str:
    name, score = deal["name"], deal["score"]
    amount = f"${deal['amount']:,}"
    signals = deal["signals"]
    if intent == "priority":
        return (
            f"{name}. {amount} in {deal['stage'].lower()}, risk {score} out of 100. "
            f"{signals[0]['detail']} Want the evidence?"
        )
    if intent == "summary":
        if scenario:
            return (
                f"{name} is in {deal['stage'].lower()} for {amount}. Its saved risk score is "
                f"{score}. In that scenario, it would be {scenario['score']}."
            )
        return (
            f"{name} is in {deal['stage'].lower()} for {amount}. Risk is {score} out of 100. "
            f"{signals[0]['detail']}"
        )
    if intent == "amount":
        return f"{name} is worth {amount}. That's the full deal value."
    if intent == "stage":
        return f"{name}'s current stage is {deal['stage']}."
    if intent == "next_step":
        return f"For {name}, the saved next step is {deal['next_step']}."
    if intent == "advice":
        remaining = _remaining(deal, scenario)
        if not remaining:
            return f"In this scenario, all listed blockers are gone. Verify that with {name}."
        signal = remaining[0]
        return f"{SIGNALS[signal['title']][1]} That addresses {signal['points']} risk points."
    if intent == "evidence":
        if scenario and re.search(
            r"\b(left|remaining|still|else|after|remains?)\b", text
        ):
            remaining = _remaining(deal, scenario)
            if not remaining:
                return "No listed blockers remain in this scenario. The saved score is unchanged."
            return f"In that scenario, {scenario['score']} points remain. " + " ".join(
                s["detail"] for s in remaining
            )
        focus = mentioned(deal, text)
        if len(focus) == 1 and not re.search(r"\bslipping\b", text):
            signal = focus[0]
            return f"{signal['source']}. {signal['detail']} That adds {signal['points']} points."
        return f"{name}, {score} points. " + " ".join(
            f"{s['source']}, {s['points']} points. {s['detail']}" for s in signals
        )
    raise ValueError(f"Unsupported query intent {intent!r}")
