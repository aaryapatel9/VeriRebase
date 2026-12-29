"""Evidence revalidation and temporal policy. No message delivery or draft generation."""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from packages.core.evidence import facts

VERSION = "impact-v1"
VERDICTS = (
    "valid",
    "historically_valid",
    "outdated",
    "correction_required",
    "unsupported",
    "needs_review",
)
NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w]|\.\d)")
HISTORICAL = re.compile(
    r"\b(?:as of|back in|previously|used to|last year|what was|what were|in 20\d\d|on \d{4}-\d\d-\d\d)\b",
    re.I,
)


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def compare_claim(claim, quote, model):
    """Premise is always a server-resolved passage. Never infer from similarity alone."""
    text = " ".join(claim.split())
    premise = " ".join(quote.split())
    if text == premise:
        return "supports", {"method": "exact"}
    if max(len(text), len(premise)) > 4096:
        return "uncertain", {"method": "length_limit"}
    # Only a single changed scalar with otherwise identical text and units.
    if (
        len(NUMBER.findall(text)) == len(NUMBER.findall(premise)) == 1
        and NUMBER.sub("#", text) == NUMBER.sub("#", premise)
        and re.search(
            r"\d\s+(?:days?|weeks?|hours?|months?|years?|kg|minutes?)\b", text, re.I
        )
        and not re.search(
            r"\b(?:up to|at least|more than|less than|over|under|about|between|or|from)\b",
            text,
            re.I,
        )
        and float(NUMBER.findall(text)[0]) != float(NUMBER.findall(premise)[0])
    ):
        return "contradicts", {"method": "single_scalar"}
    if model is None:
        return "uncertain", {"method": "no_nli"}
    scores = model.scores(premise, text)
    if scores is None:
        return "uncertain", {"method": "nli_limit"}
    info = {"method": "nli", **scores}
    if scores["contradiction"] >= 0.90:
        return "contradicts", info
    if scores["entailment"] >= 0.92 and facts(text) == facts(premise):
        return "supports", info
    if scores["neutral"] >= 0.90:
        return "neutral", info
    return "uncertain", info


@dataclass(frozen=True)
class Policy:
    delivered: datetime
    question: str | None
    scope: dict
    verified: bool
    effective: datetime | None
    intent: str
    original_scope: dict
    new_scope: dict
    evaluated: datetime
    original_effective: datetime | None = None


def decide(policy: Policy, observations: list[dict], limits: list[str]):
    """Lower explicit authority_rank is stronger. Missing authority never breaks ties."""
    p = policy
    review = "needs_review"
    if not p.question or not p.verified:
        return review, "The original claim or delivery context was not verified."
    if limits:
        return review, "Coverage is incomplete. Inspect the recorded limitations."
    if any(
        p.scope.get(k) != v
        for s in (p.original_scope, p.new_scope)
        for k, v in s.items()
    ):
        return (
            review,
            "The answer scope does not establish applicability of both revisions.",
        )
    if p.original_scope != p.new_scope:
        return review, "Applicability changed between source revisions."
    when = p.delivered
    historical = "as_of" in p.scope
    if historical:
        try:
            when = utc(p.scope["as_of"])
        except (ValueError, TypeError):
            return review, "Historical reference time is invalid."
        if when > p.delivered:
            return review, "The requested reference time follows delivery."
    elif HISTORICAL.search(p.question):
        return review, "Historical question needs an explicit as_of reference time."
    if p.original_effective and p.original_effective > when:
        return (
            review,
            "The original source was not yet effective at the requested time.",
        )
    if p.delivered > p.evaluated:
        return review, "Delivery is later than the evaluation snapshot."
    if not observations or any(x["rank"] is None for x in observations):
        return review, "Authority is missing for a relevant source."
    ranks: dict[int, set[str]] = defaultdict(set)
    for obs in observations:
        if obs["relation"] not in {"neutral", "removed"}:
            ranks[obs["rank"]].add(obs["relation"])
    if not ranks:
        return "unsupported", "No applicable passage still supports the claim."
    highest = ranks[min(ranks)]
    if len(highest) > 1 or "uncertain" in highest:
        return review, "Highest-priority evidence conflicts or is inconclusive."
    if highest == {"supports"}:
        return (
            "valid",
            "Applicable evidence at the strongest available authority supports the claim.",
        )
    if not any(
        x["changed"] and x["rank"] == min(ranks) and x["relation"] == "contradicts"
        for x in observations
    ):
        return review, "A separate authoritative source contradicts the claim."
    if not p.effective or p.intent == "unknown":
        return review, "Contradiction found, but the change date or intent is missing."
    if p.intent == "prospective_update":
        if when < p.effective:
            if (
                historical
                or p.scope.get("intent") != "current"
                or p.effective > p.evaluated
            ):
                return (
                    "historically_valid",
                    "The verified statement predates the prospective change.",
                )
            return (
                "outdated",
                "The answer was supported at delivery but the current rule has changed.",
            )
        return (
            "outdated",
            "The recorded answer used a superseded rule for the applicable date.",
        )
    if p.intent == "retroactive_correction" and p.effective <= when:
        return (
            "correction_required",
            "Authoritative retroactive evidence contradicts the verified claim at the applicable time.",
        )
    return review, "The correction was not effective at the requested time."
