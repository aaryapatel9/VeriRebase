"""Retrieve fictional policy passages, render once, then record delivery."""

import os
import re
from uuid import uuid4

import httpx
from dotenv import dotenv_values
from verirebase import RecallClient

POLICIES = {
    "Refunds": "Refund requests are accepted within 30 days.\n\nReceipts are required.",
    "Shipping": "Orders ship in three business days.",
    "Warranty": "Devices have a one-year warranty.",
}
QUESTION = "When are refund requests accepted?"


def terms(text):
    return set(re.findall(r"\w+", text.lower()))


def generate(text):
    url = os.getenv("DEMO_LLM_URL")
    if not url:
        return text, "extractive-demo-v1"
    model = os.environ["DEMO_LLM_MODEL"]
    response = httpx.post(
        url.rstrip("/") + "/chat/completions",
        headers={"Authorization": "Bearer " + os.getenv("DEMO_LLM_KEY", "local")},
        json={
            "model": model,
            "temperature": 0,
            "max_tokens": 100,
            "messages": [
                {
                    "role": "system",
                    "content": "Answer with only the verbatim sentence supported by the supplied passage.",
                },
                {"role": "user", "content": QUESTION + "\nPassage: " + text},
            ],
        },
        timeout=60,
        trust_env=False,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"], model


def run(client):
    passages = []
    for title, content in POLICIES.items():
        source = client.register_source(
            external_id="rag-" + title,
            title="Northwind " + title,
            content=content,
            idempotency_key="rag-v1-" + title,
        )
        passages.extend(client.chunks(source.source_id, source.version_id))
    best = max(passages, key=lambda p: len(terms(p.text) & terms(QUESTION)))
    text, model = generate(best.text)
    print(QUESTION, text, flush=True)
    receipt = client.track_answer(
        external_answer_id="demo-" + str(uuid4()),
        answer=text,
        question=QUESTION,
        user_ref="demo-42",
        model_ref=model,
        prompt_ref="policy-v1",
        sources=[
            {"kind": "retrieved", "version_id": best.version_id, "chunk_id": best.id}
        ],
    )
    newer = client.add_source_version(
        source_id=best.source_id,
        expected_previous_version_id=best.version_id,
        content=POLICIES["Refunds"].replace("30 days", "15 days"),
        change_intent="retroactive_correction",
        idempotency_key="rag-revision-v2",
    )
    assert newer.version_id != best.version_id
    job = client.wait(receipt.job_id, timeout=120)
    claims = client.claims(receipt.answer_id)
    assert job["state"] in {"completed", "partial"} and claims
    assert (
        client.answer(receipt.answer_id)["sources"][0]["version_id"] == best.version_id
    )
    if not os.getenv("DEMO_LLM_URL"):
        link = claims[0]["evidence"][0]
        assert link["quote"] == best.text and link["chunk_id"] == best.id
    if os.getenv("EXPECT_VERIFIED") == "1":
        assert (
            job["state"] == "completed"
            and claims[0]["evidence_status"] == "verified_support"
        )
    print(
        "Answer",
        receipt.answer_id,
        job["state"],
        job["result"]["provider"],
        claims[0]["evidence_status"],
    )
    print("Recorded revision 1, current revision", newer.revision)


if __name__ == "__main__":
    with RecallClient(
        base_url=os.getenv("VERIREBASE_URL", "http://127.0.0.1:8000"),
        api_key=os.getenv("VERIREBASE_API_KEY")
        or dotenv_values(".env").get("LOCAL_KEY"),
    ) as client:
        run(client)
