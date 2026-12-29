"""Run against the local Compose API. Repeat to verify persisted history."""

import json
import os
import time
from pathlib import Path
from urllib.request import Request, urlopen

key = (
    os.environ.get("LOCAL_KEY")
    or dict(
        line.split("=", 1)
        for line in Path(".env").read_text().splitlines()
        if "=" in line
    )["LOCAL_KEY"]
)


def call(path, body=None):
    headers = {
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "Idempotency-Key": "refund-demo-v1",
    }
    request = Request(
        "http://127.0.0.1:8000/v1/" + path,
        data=json.dumps(body).encode() if body else None,
        headers=headers,
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


first = call(
    "sources",
    {
        "title": "Refund policy",
        "external_id": "demo-refunds",
        "content": "Refunds are available within 30 days.",
    },
)
path = "sources/" + first["source_id"] + "/versions"
second = call(
    path,
    {
        "expected_previous_version_id": first["version_id"],
        "content": "Refunds are available within 15 days.",
        "change_intent": "retroactive_correction",
    },
)
for _ in range(30):
    job = call("jobs/" + second["job_id"])
    if job["state"] != "queued":
        break
    time.sleep(1)
assert job["state"] == "completed" and job["result"]["kind"] == "numeric", job["state"]
assert {first["version_id"], second["version_id"]} <= {
    v["id"] for v in call(path)["items"]
}
print("Verified both refund policy revisions and numeric change", job["id"])
