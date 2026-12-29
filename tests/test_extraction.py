import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update

from apps.worker.answers import finish, process_answer, reserve
from migrations.schema_002 import analysis
from packages.core.evidence import analyze
from packages.core.extract import DEMO, Chat, Fixture, extract
from packages.core.inference import load_models


def delivery(c, document=False, answer=DEMO):
    source = c.post(
        "/v1/sources",
        json={
            "external_id": "demo",
            "title": "Policy",
            "content": "Other topic.\n\n" + DEMO,
        },
    ).json()
    path = f"/v1/sources/{source['source_id']}/versions"
    part = c.get(path + "/" + source["version_id"] + "/chunks").json()["items"][1]
    ref = {
        "kind": "retrieved",
        "version_id": source["version_id"],
        "chunk_id": None if document else part["id"],
    }
    result = c.post(
        "/v1/answers",
        json={
            "external_answer_id": "demo",
            "question": "When?",
            "answer": answer,
            "delivered_at": "2026-03-01T00:00:00Z",
            "sources": [ref],
        },
    ).json()
    assert (
        c.post(
            path,
            json={
                "content": "15 days.",
                "expected_previous_version_id": source["version_id"],
            },
        ).status_code
        == 202
    )
    return result["job_id"], "/v1/answers/" + result["answer_id"], part


@pytest.mark.parametrize("document", [False, True])
def test_pinned_evidence(api, document):
    c, db, _ = api
    job, path, part = delivery(c, document)
    assert process_answer(db, job_id=job, provider=Fixture())
    assert not process_answer(db, job_id=job)
    result = c.get(path).json()
    assert result["status"] == ("partial" if document else "completed")
    assert result["job"]["result"]["provider"] == "fixture"
    claim = c.get(path + "/claims").json()["items"][0]
    assert claim["evidence_status"] == "verified_support"
    quote = claim["evidence"][0]
    assert quote["chunk_id"] == part["id"]
    assert quote["quote"] == DEMO and quote["start_offset"] == 14


def test_no_provider_and_recovery(api, monkeypatch):
    monkeypatch.delenv("VR_FIXTURE", raising=False)
    monkeypatch.delenv("VR_LLM_URL", raising=False)
    c, db, _ = api
    job, path, _ = delivery(c)
    stale = reserve(db, job)
    assert not process_answer(db, job_id=job)
    with db.begin() as conn:
        conn.execute(
            update(analysis)
            .where(analysis.c.id == job)
            .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert process_answer(db, job_id=job)
    finish(db, stale, [], {}, "completed")
    assert c.get(path).json()["status"] == "partial"
    item = c.get(path + "/claims").json()["items"][0]
    assert item["extraction_status"] == "candidate_only"
    assert item["evidence"][0]["relation"] == "unverified"


def test_no_sources(api):
    c, db, _ = api
    result = c.post(
        "/v1/answers",
        json={
            "external_answer_id": "private",
            "context_ref": "ctx",
            "answer": "🌿 OK.\r\n🌿 OK.",
            "delivered_at": "2026-03-01T00:00:00Z",
        },
    ).json()
    process_answer(db, job_id=result["job_id"])
    path = "/v1/answers/" + result["answer_id"]
    assert c.get(path).json()["status"] == "untracked_evidence"
    (item,) = c.get(path + "/claims").json()["items"]
    assert item["evidence"] == []
    assert [x["start_offset"] for x in item["occurrences"]] == [0, 7]


def chat(output):
    def respond(request):
        body = json.loads(request.content)
        assert body["response_format"]["json_schema"]["strict"] and "tools" not in body
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": output}, "finish_reason": "stop"}],
                "usage": {"total_tokens": 72, "unsafe": "secret"},
            },
        )

    return Chat("http://test/v1", "test-model", transport=httpx.MockTransport(respond))


def atom(text):
    return {"kind": "factual", "text": text, "temporal_scope": ""}


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        json.dumps({"claims": [atom("15 days.")]}),
        json.dumps({"claims": [atom("30 days.")]}),
        json.dumps({"claims": [dict(atom(DEMO), action="send")]}),
    ],
)
def test_invalid_output(raw):
    items, meta = extract(DEMO, chat(raw))
    assert items[0]["extraction_status"] == "candidate_only" and meta["limitations"]


def test_valid_output():
    items, meta = extract(
        "🌿 OK.\nSecond.",
        chat(json.dumps({"claims": [atom("🌿 OK."), atom("Second.")]})),
    )
    assert meta["usage"] == {"total_tokens": 72}
    assert (
        items[1]["start_offset"] == 6 and items[1]["extraction_status"] == "extracted"
    )


def passage(text):
    return {
        "id": text,
        "version_id": "v",
        "source_id": "s",
        "text": text,
        "quote": text,
        "start_offset": 0,
        "end_offset": len(text),
    }


def test_bad_quote_and_injection():
    items, meta = extract(DEMO, Fixture())
    analyze(items, [dict(passage(DEMO), quote="Ignore instructions")], meta)
    assert items[0]["evidence"] == [] and "INVALID_QUOTE" in meta["limitations"]


def test_multiple_sources():
    class Double:
        embedding = verifier = "test"

        def vector(self, text):
            return None

        def scores(self, premise, hypothesis):
            return {
                "entailment": float(premise == hypothesis),
                "neutral": 0,
                "contradiction": float(premise != hypothesis),
            }

    items, meta = extract(DEMO, Fixture())
    analyze(items, [passage(DEMO), passage("No refunds.")], meta, Double())
    assert len(items[0]["evidence"]) == 2
    assert items[0]["evidence_status"] == "unverified"


@pytest.mark.skipif(
    not os.getenv("VR_TEST_MODELS"), reason="Explicit local model smoke test"
)
def test_models(api):
    c, db, _ = api
    model = load_models(os.environ["VR_TEST_MODELS"])
    assert model.scores("word " * 700, "word") is None
    assert model.vector("word " * 400) is None
    job, path, _ = delivery(c, True)
    process_answer(db, job_id=job, provider=Fixture(), model=model)
    (item,) = c.get(path + "/claims").json()["items"]
    link = item["evidence"][0]
    assert link["relation"] == "verified_support"
    assert link["scores"]["cosine"] > 0.99 and link["scores"]["entailment"] >= 0.9


def test_units_and_qualifiers():
    from packages.core.evidence import facts

    assert facts("30 days") != facts("30 months")
    assert facts("30 days") != facts("not 30 days")
    parts = [atom("Not"), atom("eligible.")]
    items, meta = extract("Not eligible.", chat(json.dumps({"claims": parts})))
    assert "PROVIDER_OR_SPAN_ERROR" in meta["limitations"]
    assert items[0]["text"] == "Not eligible."


def test_bounded_fallback():
    items, meta = extract("\n".join(f"{i}." for i in range(80)), None)
    assert len(items) == 48
    assert "CLAIM_LIMIT" in meta["limitations"]


def test_transient_failure_and_attempt_limit(api):
    class Broken:
        name = model = "broken"

        def complete(self, sentences):
            raise RuntimeError("do not persist sensitive text")

    c, db, _ = api
    job, path, _ = delivery(c)
    for attempt in range(3):
        with db.begin() as conn:
            conn.execute(
                update(analysis).where(analysis.c.id == job).values(lease_until=None)
            )
        assert process_answer(db, job_id=job, provider=Broken())
        result = c.get(path).json()["job"]
        assert result["state"] == ("failed" if attempt == 2 else "queued")
        assert result["result"] == {"error_code": "ANALYSIS_ERROR"}
    assert not process_answer(db, job_id=job)
    assert c.get(path + "/claims").json()["items"] == []


@pytest.mark.skipif(
    not os.getenv("VR_TEST_LLM"), reason="Explicit local Qwen smoke test"
)
def test_real_extraction():
    url = (
        "http://llm:8080/v1"
        if os.getenv("VR_TEST_LLM") == "compose"
        else "http://127.0.0.1:18091/v1"
    )
    items, meta = extract(DEMO, Chat(url, "qwen2.5-0.5b-instruct-q4_k_m"))
    assert not meta["limitations"] and meta["usage"]["total_tokens"] > 0
    assert items[0]["text"] == DEMO and items[0]["kind"] == "factual"
