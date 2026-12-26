"""Small offline intent model for the read side of a voice CRM.

Fit a TF-IDF nearest-neighbor classifier once, on our own synthetic utterances.
Only conversational queries are labels. A prediction cannot authorize a change.
"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter, defaultdict
from heapq import nlargest

from .semantic import resolve

TRAINING = {
    "priority": (
        "which deal is most likely to slip",
        "show the highest risk opportunity",
        "what needs my attention",
        "where should I focus first",
        "most urgent account",
        "which customer is in trouble",
        "which account should I call first",
        "what's most at risk",
        "what deal is falling behind",
        "give me the worst one",
        "what is my most important deal",
        "which deal should I focus on",
        "where am I exposed",
        "which one is slipping away",
        "what is my priority",
        "top risk today",
        "which deal is in danger",
        "who needs help today",
        "what's my riskiest sale",
        "tell me where to start",
        "biggest red flag in the pipeline",
        "which should I prioritize",
        "where should I focus",
        "who should I call first",
        "which opportunity is going sideways",
        "what's slipping",
        "show the riskiest deal",
    ),
    "evidence": (
        "why",
        "why is that",
        "why is it risky",
        "what are the risk factors",
        "back that up",
        "how do you know",
        "where did you get that",
        "what is behind the score",
        "what's blocking the deal",
        "list the blockers",
        "what proof do you have",
        "what is the main blocker",
        "read me the sources",
        "show your work",
        "what makes you say that",
        "give me some proof",
        "what is driving that number",
        "what's going wrong",
        "give me a risk breakdown",
        "explain the risks",
        "give me the evidence",
        "what happened there",
        "why so high",
        "what are the warning signs",
        "what are you basing that on",
        "explain the score",
        "cite the evidence",
        "can you explain that",
        "what is hurting this deal",
        "what happened",
        "tell me more",
        "break it down",
        "what are the issues",
        "which signals are you using",
        "what are the red flags",
        "what is holding it up",
    ),
    "summary": (
        "tell me about this customer",
        "catch me up",
        "how are we doing on this",
        "what is the risk score",
        "brief me",
        "give me a summary",
        "what's the status",
        "what do we know",
        "open the account",
        "deal details",
        "read it out",
        "pull up this opportunity",
        "switch to",
        "how risky is this deal",
        "show me",
        "take me through the deal",
        "what about",
        "how's it going",
        "give me a quick update",
        "get me up to speed",
        "give me the rundown",
        "give me the latest on this deal",
        "tell me the score",
        "how serious is the risk",
        "what is going on with",
        "is this deal at risk",
    ),
    "compare": (
        "how do they compare",
        "compare these two deals",
        "versus",
        "vs",
        "which one is riskier",
        "stack them up",
        "compare the pipeline",
        "rank all the opportunities",
        "give me the leaderboard",
        "list the accounts",
        "what other deals do I have",
        "read the pipeline",
        "what are my options",
        "all three opportunities",
        "show the portfolio",
        "overview of the pipeline",
        "what else is in the pipeline",
        "what is my total pipeline worth",
        "what is the difference",
        "how does it stack up",
        "which is safer",
        "what is on my list of deals",
        "which other accounts need attention",
        "show me all the deals",
        "what deals can I look at",
        "which is the safest deal",
    ),
    "advice": (
        "what should I do now",
        "how do we save it",
        "give me your recommendation",
        "recommend an action",
        "what do you suggest",
        "how can we unblock the deal",
        "what's the best move",
        "where do I go from here",
        "who should I talk to",
        "what should I ask them",
        "how do I fix this",
        "give me some advice",
        "what would you do",
        "what should I do next",
        "how do we reduce the risk",
        "how can I get that score down",
        "what can I do to help close it",
        "tell me what to do next",
        "how do I bring that risk down",
        "what action do you recommend",
        "what should I say",
        "how can we win",
        "what's our play",
        "what would you suggest as the next step",
    ),
    "next_step": (
        "read back my next step",
        "what is the next action",
        "what do we have planned",
        "current action item",
        "what's on file for follow up",
        "what's scheduled",
        "what is the follow up",
        "what is our next step",
        "next steps",
        "what did we plan",
        "what task is saved",
        "next step on record",
    ),
    "stage": (
        "has this entered discovery",
        "is the deal at proposal yet",
        "which stage are they in",
        "what stage is the opportunity at",
        "pipeline stage",
        "what phase are we in",
        "where are we in the sales cycle",
        "are we on hold",
        "is this in negotiation",
        "tell me the current stage",
        "what sales stage are they in",
    ),
    "amount": (
        "amount",
        "what is the deal size",
        "what's the contract value",
        "how much is on the line",
        "what's at stake in dollars",
        "how much is it worth",
        "how much revenue is at risk",
        "how big is this deal",
        "give me a dollar figure",
        "what is that worth",
        "how much money",
        "total value of the opportunity",
    ),
    "history": (
        "read the most recent change",
        "what did you save",
        "what changed",
        "did that go through",
        "was that saved",
        "show the audit log",
        "read me the receipt",
        "read back the last update",
        "what was the last write",
        "read the last save",
        "what did you just do",
        "did you write anything",
        "confirm the update went through",
        "what was the last update",
        "did we change anything",
        "was it applied",
        "did that stick",
        "is it saved in the CRM",
        "show the history",
    ),
    "unknown": (
        "what time is it",
        "do I have any mail",
        "is it raining",
        "what is the weather like",
        "what is your name",
        "tell me a joke",
        "open my calendar",
        "what day is it",
        "play some music",
        "sing me a song",
        "call my mom",
        "what is the capital",
        "what is the meaning of life",
    ),
    "help": (
        "help",
        "what can you do",
        "instructions",
        "what can I ask about",
        "how does this work",
        "what are the commands",
        "what do I say",
        "how do I use this service",
        "how do I get started",
        "who are you",
        "what are you able to do",
        "how do I make a change",
        "what can I say here",
    ),
}

# Deal names identify records separately. They provide no evidence of query type.
_SKIP = {"a", "an", "the", "atlas", "beacon", "cedar", "please", "hey", "um", "uh"}


def _features(text: str) -> dict[str, float]:
    words = [
        w for w in re.findall("[a-z0-9]+", text.lower()) if w not in _SKIP and w != "s"
    ]
    features = dict.fromkeys(words, 1.0)
    for a, b in itertools.pairwise(words):
        features[f"{a} {b}"] = 0.7
    # Soft matching for morphology and small recognition errors.
    for w in words:
        for i in range(len(w) - 2):
            features[f"#{w[i : i + 3]}"] = 0.23
    return features


class QueryModel:
    """Cosine k-NN with inverse-document-frequency weights and an abstention floor."""

    def __init__(self, examples: dict[str, tuple[str, ...]]):
        rows = [
            (label, _features(line))
            for label, lines in examples.items()
            for line in lines
        ]
        counts = Counter(key for _, features in rows for key in features)
        self.idf = {
            k: 1 + math.log((1 + len(rows)) / (1 + n)) for k, n in counts.items()
        }
        self.rows = [(label, self.vector(features)) for label, features in rows]

    def vector(self, features: dict[str, float]) -> dict[str, float]:
        weights = {k: weight * self.idf.get(k, 4.0) for k, weight in features.items()}
        norm = math.sqrt(sum(v * v for v in weights.values()))
        return {k: v / norm for k, v in weights.items()}

    def predict(self, text: str) -> tuple[str, float]:
        query = self.vector(_features(text))
        if not query:
            return "unknown", 0.0
        neighbors = nlargest(
            5,
            (
                (sum(v * row.get(k, 0.0) for k, v in query.items()), label)
                for label, row in self.rows
            ),
        )
        votes: dict[str, float] = defaultdict(float)
        for similarity, label in neighbors:
            votes[label] += similarity**3
        best = max(votes, key=votes.get)
        score = next(similarity for similarity, label in neighbors if label == best)
        # Similarity, not a calibrated probability. Reject out-of-vocabulary inputs.
        return (best if score >= 0.32 else "unknown"), round(score, 4)


_MODEL = QueryModel(TRAINING)


def classify(text: str) -> tuple[str, float]:
    return resolve(text, _MODEL.predict(text))
