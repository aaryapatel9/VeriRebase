from dataclasses import replace
from datetime import UTC, datetime

import pytest

from packages.core.impact import Policy, compare_claim, decide

OLD = datetime(2025, 1, 1, tzinfo=UTC)
MID = datetime(2025, 6, 1, tzinfo=UTC)
NEW = datetime(2025, 10, 1, tzinfo=UTC)
NOW = datetime(2026, 1, 1, tzinfo=UTC)
policy = Policy(
    MID, "Refund deadline?", {}, True, OLD, "retroactive_correction", {}, {}, NOW
)


def observation(relation, rank=1, changed=True):
    return {"relation": relation, "rank": rank, "changed": changed}


@pytest.mark.parametrize(
    "updates,expected",
    [
        ({}, "correction_required"),
        ({"effective": None}, "needs_review"),
        ({"intent": "unknown"}, "needs_review"),
        ({"verified": False}, "needs_review"),
        ({"question": None}, "needs_review"),
        ({"original_scope": {"region": "UK"}}, "needs_review"),
        ({"original_effective": NEW}, "needs_review"),
        ({"intent": "prospective_update", "effective": NEW}, "historically_valid"),
        (
            {
                "intent": "prospective_update",
                "effective": NEW,
                "scope": {"intent": "current"},
            },
            "outdated",
        ),
        ({"intent": "prospective_update"}, "outdated"),
        (
            {
                "intent": "prospective_update",
                "effective": NEW,
                "question": "What was the rule?",
                "scope": {"as_of": "2025-02-01"},
            },
            "historically_valid",
        ),
        ({"question": "What was the refund rule?"}, "needs_review"),
        ({"scope": {"as_of": "bad"}}, "needs_review"),
        ({"effective": NEW}, "needs_review"),
    ],
)
def test_time(updates, expected):
    assert (
        decide(replace(policy, **updates), [observation("contradicts")], [])[0]
        == expected
    )


@pytest.mark.parametrize(
    "other,expected",
    [
        ([observation("removed")], "unsupported"),
        ([observation("removed"), observation("supports", 2, False)], "valid"),
        (
            [observation("contradicts"), observation("supports", 1, False)],
            "needs_review",
        ),
        ([observation("contradicts", 3), observation("supports", 1, False)], "valid"),
        (
            [observation("contradicts"), observation("supports", 3, False)],
            "correction_required",
        ),
        ([observation("contradicts", None)], "needs_review"),
        ([observation("uncertain")], "needs_review"),
    ],
)
def test_authority(other, expected):
    assert decide(policy, other, [])[0] == expected


def test_nli():
    class Model:
        def scores(self, premise, hypothesis):
            assert premise == "Goods ship free." and hypothesis == "Shipping is free."
            return {"entailment": 0.96, "contradiction": 0.01, "neutral": 0.03}

    assert (
        compare_claim("Shipping is free.", "Goods ship free.", Model())[0] == "supports"
    )
    assert compare_claim("30 days", "15 days", None)[0] == "contradicts"
    assert compare_claim("At least 30 days", "At least 15 days", None)[0] == "uncertain"
    assert compare_claim("30 days", "30 months", None)[0] == "uncertain"
