from packages.core.impact import VERDICTS
from packages.evaluation.impacts import cases, run, score


def test_seed_evaluation():
    data = cases()
    assert len({c["name"] for c in data}) == len(data)
    assert {c["gold"] for c in data} == set(VERDICTS)
    baseline = run(data, "all")
    rules = run(data, "rules")
    assert rules["candidates"] < baseline["candidates"] == len(data)
    assert rules["candidate_recall"] == 1
    assert rules["nli_calls"] == 0
    assert rules["abstentions"] > 0
    assert sum(sum(row.values()) for row in rules["confusion"].values()) == len(data)


def test_missed_and_abstained_positives_count_against_recall():
    report = score(
        [
            {"selected": False, "prediction": "valid", "gold": "outdated"},
            {
                "selected": True,
                "prediction": "needs_review",
                "gold": "correction_required",
            },
            {"selected": True, "prediction": "outdated", "gold": "valid"},
        ]
    )
    assert report["candidate_recall"] == 0.5
    assert report["fn"] == 2 and report["fp"] == 1
    assert report["recall"] == report["precision"] == report["resolved_accuracy"] == 0
