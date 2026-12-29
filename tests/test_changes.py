import json

import httpx
import pytest

from packages.core.alignment import segment
from packages.core.changes import Advisor, Settings, compare_passages
from packages.core.passages import split_version


def chunks(text):
    return list(
        split_version(
            {"id": "v", "project_id": "p", "source_id": "s", "normalized_content": text}
        )
    )


def compare(a, b, **kwargs):
    return compare_passages(chunks(a), chunks(b), **kwargs)


def test_unicode_and_sections():
    text = "# Shipping\n## EU\n- 🌿 Café   3 kg\n- 4 kg\n\n" + "long " * 440
    pieces = segment(chunks(text))
    assert pieces[2].path == ("Shipping", "EU")
    assert pieces[2].text == "- 🌿 Café   3 kg"
    assert len(pieces) > 5
    for piece in pieces:
        assert text[piece.start_offset : piece.end_offset] == piece.text
        assert len(piece.text) <= 900


@pytest.mark.parametrize(
    "old,new,expected",
    [
        ("Return within 30 days", "Return within 15 days", "number"),
        ("Offer until 2026-04-07", "Offer until 2026-07-04", "date"),
        ("Refunds allowed", "Refunds not allowed", "negation"),
        ("Fee USD 30", "Fee EUR 30", "unit_or_currency"),
        ("Delivery in 10 days", "Delivery in 10 hours", "unit_or_currency"),
        ("A 10 B 20", "A 20 B 10", "number"),
        ("$10", "$15", "number"),
        ("10", "12", "number"),
    ],
)
def test_material(old, new, expected):
    (row,) = compare(old, new)["passages"]
    assert row["classification"] == "material"
    assert expected in row["signals"]["changed"]


def test_moves_duplicates_and_addition():
    result = compare("Alpha\n\nBeta\n\nBeta", "Beta\n\nNew\n\nAlpha\n\nBeta")
    assert result["counts"] == {"moved": 1, "equivalent": 2, "added": 1}
    assert compare("a   b", "a b")["counts"] == {"equivalent": 1}
    assert compare("x\n\nx", "x")["counts"] == {"equivalent": 1, "removed": 1}


def test_context():
    changes = compare("# UK\nApply now", "# EU\nApply now")["passages"]
    assert any(
        p["kind"] == "moved" and p["classification"] == "review" for p in changes
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_split(reverse):
    a, b = "Part one. Part two.", "Part one.\n\nPart two."
    rows = compare(b, a)["passages"] if reverse else compare(a, b)["passages"]
    assert len(rows) == 3 and all(r["kind"] == "unknown" for r in rows)
    assert sum(bool(r["old"]) for r in rows) == (2 if reverse else 1)


def test_tie():
    data = compare("Plan A applies.\n\nPlan B applies.", "Plan C applies.")
    assert data["counts"] == {"unknown": 3}


class Model:
    embedding = verifier = "controlled"

    def __init__(self, values):
        self.values = iter(values)
        self.pairs = []

    def vector(self, text):
        return None

    def scores(self, premise, hypothesis):
        self.pairs.append((premise, hypothesis))
        value = next(self.values)
        return (
            None
            if not value
            else {
                "entailment": float(value == "e"),
                "contradiction": float(value == "c"),
                "neutral": float(value == "n"),
            }
        )


@pytest.mark.parametrize(
    "values,label",
    [
        (("e", "e"), "equivalent"),
        (("c", "n"), "contradiction"),
        (("n", "e"), "old_entails_new"),
        (("e", "n"), "new_entails_old"),
        (("n", "n"), "unknown"),
        ((None, None), "unknown"),
    ],
)
def test_direction(values, label):
    model = Model(values)
    a, b = "Cards are accepted.", "Cards are welcome."
    (row,) = compare(a, b, model=model)["passages"]
    assert row["classification"] == label
    assert model.pairs == [(b, a), (a, b)]


def test_advisor():
    sent = []

    def reply(request):
        payload = json.loads(request.content)
        sent.append(payload)
        assert "tools" not in payload
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"label":"narrowed"}'},
                    }
                ]
            },
        )

    advisor = Advisor(
        "https://example.invalid", "mock", transport=httpx.MockTransport(reply)
    )
    compare("Delay 2 days", "Delay 3 days", advisor=advisor)
    compare("Cards accepted", "Cards welcome", model=Model(["e", "e"]), advisor=advisor)
    assert not sent
    (row,) = compare("Cards accepted", "Cards accepted online", advisor=advisor)[
        "passages"
    ]
    assert row["classification"] == "narrowed" and len(sent) == 1
    with pytest.raises(ValueError):
        Settings(alignment=-1)


def test_preserve_unmatched_and_bound_work():
    old = "\n\n".join(f"Plan {i} ends early." for i in range(140))
    new = "\n\n".join(f"Plan {i} starts now." for i in range(140))
    result = compare(old, new, model=Model(["n"] * 64))
    assert {"BOUNDED_ALIGNMENT", "EMBEDDING_BUDGET"} <= set(result["limitations"])
    for side in ("old", "new"):
        offsets = [r[side]["start_offset"] for r in result["passages"] if r[side]]
        assert len(offsets) == len(set(offsets)) == 140
    assert result["nli_pairs"] <= 32


def test_reject_extra_model_fields():
    def reply(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"label":"material","action":"send"}'},
                    }
                ]
            },
        )

    advisor = Advisor(
        "https://example.invalid", "mock", transport=httpx.MockTransport(reply)
    )
    result = compare("Fees apply", "Fees apply on arrival", advisor=advisor)
    assert result["limitations"] == ["ADVISOR_ERROR"]
    assert result["passages"][0]["classification"] == "unknown"


def test_benchmark():
    from packages.evaluation.changes import cases, run

    examples = cases()
    assert len({row[0] for row in examples}) == len(examples)
    assert all(row[3] in {"same", "change", "unknown"} for row in examples)
    for method in ("lines", "rules"):
        report = run(examples, method)
        assert report["total"] == len(report["results"]) == len(examples)
        assert report["correct"] == sum(
            r["prediction"] == r["gold"] for r in report["results"]
        )


def test_model_failure_fallback(api, monkeypatch):
    from apps.worker.changes import process

    c, engine, _ = api
    first = c.post(
        "/v1/sources",
        json={
            "title": "Returns",
            "external_id": "returns",
            "content": "Limit 30 days.",
        },
    ).json()
    path = "/v1/sources/" + first["source_id"]
    revision = c.post(
        path + "/versions",
        json={
            "expected_previous_version_id": first["version_id"],
            "content": "Limit 15 days.",
        },
    ).json()
    monkeypatch.setenv("VR_MODELS", "missing")
    assert process(engine, job_id=revision["job_id"])
    data = c.get(path + "/changes").json()["items"][0]
    assert data["summary"]["limitations"] == ["MODELS_UNAVAILABLE"]
    assert data["passages"][0]["classification"] == "material"
