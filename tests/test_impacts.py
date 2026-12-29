import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from apps.api.db import issue_key
from apps.worker.answers import process_answer
from apps.worker.changes import process
from apps.worker.impacts import finish, process_impact, reserve
from apps.worker.outbox import dispatch
from migrations.schema_004 import outbox, runs
from packages.core.extract import DEMO, Fixture
from packages.core.inference import load_models

NEXT = DEMO.replace("30", "15")
DATE = "2024-01-01T00:00:00Z"


def register(c, rank=1, name="a", scope=None):
    source = c.post(
        "/v1/sources",
        json={
            "title": "Policy " + name,
            "external_id": name,
            "authority_rank": rank,
            "content": DEMO + "\n\nShipping is free.",
            "scope": scope or {},
        },
    ).json()
    path = "/v1/sources/" + source["source_id"]
    part = c.get(path + "/versions/" + source["version_id"] + "/chunks").json()[
        "items"
    ][0]
    return source, {
        "kind": "cited",
        "version_id": source["version_id"],
        "chunk_id": part["id"],
    }


def deliver(c, engine, refs, late=False, **values):
    data = {
        "question": "When?",
        "answer": DEMO,
        "external_answer_id": str(uuid4()),
        "delivered_at": "2025-01-01T00:00:00Z",
        "sources": refs,
        **values,
    }
    response = c.post("/v1/answers", json=data)
    assert response.status_code == 202
    record = response.json()
    if not late:
        assert process_answer(engine, job_id=record["job_id"], provider=Fixture())
    return record


def revise(c, engine, source, text=NEXT, withdraw=False, **values):
    path = "/v1/sources/" + source["source_id"]
    body = {
        "expected_previous_version_id": source["version_id"],
        "change_intent": "retroactive_correction",
        "effective_from": DATE,
        **values,
    }
    if not withdraw:
        body["content"] = text
    res = c.post(path + ("/withdraw" if withdraw else "/versions"), json=body)
    assert res.status_code == 202
    event = res.json()["job_id"]
    assert process(engine, job_id=event)
    job = c.get("/v1/jobs/" + event).json()["result"]["impact_job_id"]
    assert job == c.get(path + "/changes").json()["items"][0]["impact_job_id"]
    return event, job, res.json()


def results(c, engine, job, **kwargs):
    assert process_impact(engine, job_id=job, **kwargs)
    status = c.get("/v1/jobs/" + job).json()
    assert status["state"] in {"completed", "partial"}, status
    assert not process_impact(engine, job_id=job)
    rows = c.get("/v1/impacts", params={"job_id": job}).json()["items"]
    return [c.get("/v1/impacts/" + r["id"]).json() for r in rows]


def test_round_trip(api):
    c, e, p = api
    source, ref = register(c)
    record = deliver(c, e, [ref, dict(ref, kind="retrieved")])
    event, job, _ = revise(c, e, source)
    (row,) = results(c, e, job)
    assert (
        row["verdict"] == "correction_required"
        and row["candidate_reason"] == "linked_chunk_changed"
    )
    assert row["evidence_json"]["original"][0]["quote"] == DEMO
    assert row["evidence_json"]["current"][0]["quote"] == NEXT
    assert row["answer"] == DEMO and row["answer_id"] == record["answer_id"]
    assert not c.get("/v1/impacts?verdict=valid").json()["items"]
    assert c.get("/v1/impacts?verdict=bad").status_code == 422
    payload = {"change_event_id": event}
    headers = {"Idempotency-Key": "once"}
    rerun = c.post("/v1/analysis/jobs", json=payload, headers=headers)
    assert rerun.status_code == 202
    assert (
        rerun.json()
        == c.post("/v1/analysis/jobs", json=payload, headers=headers).json()
    )
    assert c.post("/v1/analysis/jobs", json=payload).status_code == 409
    (second,) = results(c, e, rerun.json()["job_id"])
    assert row["algorithm_version"] != second["algorithm_version"]
    page = c.get(
        "/v1/impacts",
        params={
            "source_id": source["source_id"],
            "change_event_id": event,
            "answer_id": record["answer_id"],
            "limit": 1,
        },
    ).json()
    assert (
        page["next_cursor"]
        and len(c.get("/v1/impacts?cursor=" + page["next_cursor"]).json()["items"]) == 1
    )
    c.headers["authorization"] = "Bearer " + issue_key(e, p, "read")
    assert c.post("/v1/analysis/jobs", json=payload).status_code == 403
    c.headers["authorization"] = "Bearer " + issue_key(e, str(uuid4()))
    assert c.get("/v1/impacts").json()["items"] == []
    assert c.get("/v1/impacts/" + row["id"]).status_code == 404
    assert c.get("/v1/jobs/" + job).status_code == 404
    assert c.post("/v1/analysis/jobs", json=payload).status_code == 404


@pytest.mark.parametrize(
    "rank,other,withdraw,expected",
    [
        (1, None, True, "unsupported"),
        (2, 1, False, "valid"),
        (1, 1, False, "needs_review"),
        (1, 2, True, "valid"),
        (None, None, False, "needs_review"),
    ],
)
def test_alternatives(api, rank, other, withdraw, expected):
    c, e, _ = api
    source, ref = register(c, rank)
    refs = [ref]
    if other:
        refs.append(register(c, other, "b")[1])
    deliver(c, e, refs)
    _, job, new = revise(c, e, source, withdraw=withdraw)
    (row,) = results(c, e, job)
    assert row["verdict"] == expected
    if withdraw:
        assert row["candidate_reason"] == "source_deleted"
        assert (
            c.post(
                "/v1/answers",
                json={
                    "delivered_at": DATE,
                    "external_answer_id": "bad",
                    "answer": "test",
                    "question": "?",
                    "sources": [{"kind": "cited", "version_id": new["version_id"]}],
                },
            ).status_code
            == 422
        )


def test_skip_and_reach_older_versions(api):
    c, e, _ = api
    source, ref = register(c)
    deliver(c, e, [ref])
    _, job, new = revise(c, e, source, text=DEMO + "\n\nShipping costs $4.")
    assert not results(c, e, job)
    report = c.get("/v1/jobs/" + job).json()["result"]
    assert report["linked"] == report["skipped"] == 1 and report["pairs"] == 0
    _, job, _ = revise(c, e, new)
    (row,) = results(c, e, job)
    assert (
        row["candidate_reason"] == "earlier_revision"
        and row["verdict"] == "correction_required"
    )


@pytest.mark.parametrize("in_flight", [False, True])
def test_late_claim(api, in_flight):
    c, e, _ = api
    source, ref = register(c)
    receipt = deliver(c, e, [ref], late=True)
    _, job, _ = revise(c, e, source)
    if in_flight:
        active = reserve(e, job)
    else:
        assert not results(c, e, job)
    process_answer(e, job_id=receipt["job_id"], provider=Fixture())
    if in_flight:
        finish(e, active, [], {"truncated": False, "unresolved_answers": 1})
    (row,) = results(c, e, job)
    assert row["verdict"] == "correction_required"


def test_incomplete_document(api):
    c, e, _ = api
    source, ref = register(c)
    deliver(c, e, [dict(ref, chunk_id=None)], answer="Maybe tomorrow.")
    _, job, _ = revise(c, e, source)
    (row,) = results(c, e, job)
    assert row["candidate_reason"] == "document_reference_only"
    assert row["verdict"] == "needs_review"
    state = c.get("/v1/jobs/" + job).json()
    assert state["state"] == "partial" and state["result"]["completed"] == 0


def test_reclaim(api):
    c, e, _ = api
    source, ref = register(c)
    deliver(c, e, [ref])
    _, job, _ = revise(c, e, source)
    stale = reserve(e, job)
    assert not reserve(e, job)
    with e.begin() as conn:
        conn.execute(
            update(runs)
            .where(runs.c.id == job)
            .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert results(c, e, job)
    finish(e, stale, [], {"error_code": "STALE"})
    assert c.get("/v1/jobs/" + job).json()["state"] == "completed"


def test_refresh_latest_fences_previous_lease(api):
    c, e, _ = api
    source, ref = register(c)
    receipt = deliver(c, e, [ref], late=True)
    event, job, _ = revise(c, e, source)
    assert not results(c, e, job)
    latest = c.post("/v1/analysis/jobs", json={"change_event_id": event}).json()[
        "job_id"
    ]
    stale = reserve(e, latest)
    finish(e, stale, [], {"truncated": False, "unresolved_answers": 1})
    process_answer(e, job_id=receipt["job_id"], provider=Fixture())
    current = reserve(e, latest)
    assert stale["attempts"] == current["attempts"]
    finish(e, stale, [], {"error_code": "STALE"})
    assert c.get("/v1/jobs/" + latest).json()["state"] == "running"
    assert not reserve(e, job)


def test_bounded_work(api, monkeypatch):
    c, e, _ = api
    source, ref = register(c)
    for _ in range(2):
        deliver(c, e, [ref])
    _, job, _ = revise(c, e, source)
    monkeypatch.setattr("apps.worker.impacts.MAX_CANDIDATES", 1)
    assert len(results(c, e, job)) == 1
    status = c.get("/v1/jobs/" + job).json()
    assert status["state"] == "partial" and status["result"]["truncated"]
    assert status["result"]["candidates"] == 2


def test_worker_retry_limit(api, monkeypatch):
    c, e, _ = api
    source, ref = register(c)
    deliver(c, e, [ref])
    _, job, _ = revise(c, e, source)

    def fault(*args, **kwargs):
        raise RuntimeError("sensitive content")

    monkeypatch.setattr("apps.worker.impacts.analyze", fault)
    for state in ("queued", "queued", "failed"):
        assert process_impact(e, job_id=job)
        status = c.get("/v1/jobs/" + job)
        assert status.json()["state"] == state and "sensitive" not in status.text
        assert not process_impact(e, job_id=job)
        with e.begin() as conn:
            conn.execute(runs.update().where(runs.c.id == job).values(lease_until=None))
    assert not process_impact(e, job_id=job)


def test_broker_retry(api):
    c, e, _ = api
    source, ref = register(c)
    receipt = deliver(c, e, [ref], late=True)
    # Isolate the dispatcher when a persistent test DB contains older jobs.
    with e.connect() as conn:
        project = conn.scalar(
            select(outbox.c.project_id).where(outbox.c.resource_id == receipt["job_id"])
        )

    def down(kind, identifier):
        raise ConnectionError("sensitive")

    assert dispatch(e, down, project=project) == 0
    with e.begin() as conn:
        row = conn.execute(
            select(outbox).filter_by(resource_id=receipt["job_id"])
        ).one()
        assert row.attempts == 1 and not row.published_at and row.retry_at
        conn.execute(outbox.update().where(outbox.c.id == row.id).values(retry_at=None))
    sent = []
    assert dispatch(e, lambda k, v: sent.append((k, v)), project=project) == 1
    assert sent == [("answer", receipt["job_id"])]
    assert dispatch(e, down, project=project) == 0


@pytest.mark.skipif(not os.getenv("VR_TEST_MODELS"), reason="local inference")
def test_real_nli(api):
    c, e, _ = api
    source, ref = register(c)
    deliver(c, e, [ref])
    _, job, _ = revise(
        c, e, source, text="Refund requests are not accepted within 30 days."
    )
    model = load_models(os.environ["VR_TEST_MODELS"])
    (row,) = results(c, e, job, model=model)
    assert row["scores_json"][0]["method"] == "nli"
    assert row["verdict"] == "correction_required"
