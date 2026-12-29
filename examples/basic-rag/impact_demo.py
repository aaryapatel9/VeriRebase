"""Repeatable fictional deliveries. Requires the refund fixture or local model stack."""

import os
from datetime import UTC, datetime

from dotenv import dotenv_values
from verirebase import RecallClient

CLAIM = "Refund requests are accepted within 30 days."
CASES = [
    ("Correction", "retroactive_correction", "2024-01-01", "correction_required"),
    ("Historical", "prospective_update", "2025-06-01", "historically_valid"),
    ("Ambiguous", "unknown", None, "needs_review"),
    ("Unrelated", "unknown", None, "skipped"),
]


def run(client):
    waiting = []
    for name, intent, date, expected in CASES:
        key = "impact-v1-" + name
        source = client.register_source(
            external_id=key,
            title="Northwind · " + name,
            authority_rank=1,
            content=CLAIM + "\n\nDelivery is free.",
            idempotency_key=key,
        )
        part = client.chunks(source.source_id, source.version_id)[0]
        print(name, part.text, flush=True)
        record = client.track_answer(
            external_answer_id=key,
            question="When are refunds accepted?",
            answer=part.text,
            delivered_at=datetime(2025, 1, 1, tzinfo=UTC),
            sources=[
                {"kind": "cited", "version_id": source.version_id, "chunk_id": part.id}
            ],
            idempotency_key=key,
        )
        waiting.append((key, source, record, intent, date, expected))
    jobs = []
    for key, source, record, intent, date, expected in waiting:
        client.wait(record.job_id, timeout=120)
        revised = client.add_source_version(
            source_id=source.source_id,
            expected_previous_version_id=source.version_id,
            content=CLAIM + "\n\nDelivery costs $3."
            if expected == "skipped"
            else CLAIM.replace("30", "15") + "\n\nDelivery is free.",
            change_intent=intent,
            effective_from=date + "T00:00:00Z" if date else None,
            idempotency_key=key,
        )
        jobs.append((key, revised.job_id, expected))
    for key, event, expected in jobs:
        comparison = client.wait(event)
        job = client.wait(comparison["result"]["impact_job_id"], timeout=120)
        results = client.impacts(job_id=job["id"])["items"]
        actual = client.impact(results[0]["id"])["verdict"] if results else "skipped"
        print(key, actual, job["result"])
        assert actual == expected and job["result"]["linked"] == 1
        assert len(results) == int(expected != "skipped")


if __name__ == "__main__":
    with RecallClient(
        base_url=os.getenv("VERIREBASE_URL", "http://127.0.0.1:8000"),
        api_key=os.getenv("VERIREBASE_API_KEY")
        or dotenv_values(".env").get("LOCAL_KEY"),
    ) as client:
        run(client)
