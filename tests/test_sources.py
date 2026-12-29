import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from apps.api import main
from apps.api.db import issue_key
from apps.worker.tasks import process
from migrations.schema_001 import metadata


@pytest.fixture
def api(tmp_path, monkeypatch):
    engine = create_engine(
        os.getenv("TEST_DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    )
    if engine.dialect.name == "sqlite":
        metadata.create_all(engine)
    monkeypatch.setattr(main, "engine", engine)
    project = str(uuid4())
    key = issue_key(engine, project)
    with TestClient(main.app, headers={"Authorization": "Bearer " + key}) as c:
        yield c, engine, project
    engine.dispose()


doc = {"title": "Refunds", "external_id": "policy", "content": "30 days\r\n"}
route = "/v1/sources"


def test_history(api):
    c, e, _ = api
    headers = {"Idempotency-Key": "one"}
    first = c.post(route, json=doc, headers=headers)
    assert first.status_code == 201
    assert c.post(route, json=doc, headers=headers).json() == first.json()
    assert (
        c.post(route, json=dict(doc, title="New"), headers=headers).status_code == 409
    )
    assert c.post(route, json=doc).status_code == 409
    last = first.json()
    url = route + "/" + last["source_id"] + "/versions"
    for i, body in enumerate(["15 days", "30 days\n", "30 days\n"], 2):
        payload = {
            "content": body,
            "expected_previous_version_id": last["version_id"],
            "scope": {"region": str(i)},
        }
        h = {"Idempotency-Key": str(i)}
        res = c.post(url, json=payload, headers=h)
        assert res.status_code == 202
        last = res.json()
        assert last["revision"] == i
        assert c.post(url, json=payload, headers=h).json() == last
        assert c.post(url, json=payload).status_code == 409
        assert process(e)
        job = c.get("/v1/jobs/" + last["job_id"]).json()
        assert job["state"] == "completed"
        assert job["result"]["kind"] == ("metadata" if i == 4 else "numeric")
    e.dispose()
    page = c.get(url + "?limit=2").json()
    assert [v["revision"] for v in page["items"]] == [4, 3]
    rest = c.get(url, params={"cursor": page["next_cursor"]}).json()
    assert rest["items"][-1]["normalized_content"] == "30 days\n"
    assert rest["items"][-1]["raw_content"] == doc["content"]
    assert rest["next_cursor"] is None


def test_access(api):
    c, e, p = api
    assert c.post(route, json=dict(doc, project_id=p)).status_code == 422
    assert c.post(route, json=dict(doc, content=" ")).status_code == 422
    source = c.post(route, json=doc).json()
    url = route + "/" + source["source_id"] + "/versions"
    c.headers["authorization"] = "Bearer " + issue_key(e, p, "read")
    assert c.get(url).status_code == 200
    assert c.post(route, json=doc).status_code == 403
    c.headers["authorization"] = "Bearer " + issue_key(e, str(uuid4()))
    assert not c.get(route).json()["items"]
    assert c.get(url).status_code == 404
    assert (
        c.post(
            url,
            json={"content": "x", "expected_previous_version_id": source["version_id"]},
        ).status_code
        == 404
    )
    c.headers.clear()
    assert c.get(route).status_code == 401
    assert c.get("/v1/health/live").status_code == 200


def test_unchanged_retry(api):
    c, _, _ = api
    source = c.post(route, json=doc).json()
    path = route + "/" + source["source_id"] + "/versions"
    body = {
        "content": doc["content"],
        "expected_previous_version_id": source["version_id"],
    }
    headers = {"Idempotency-Key": "retry"}
    first = c.post(path, json=body, headers=headers).json()
    assert first["status"] == "unchanged"
    assert c.post(path, json=dict(body, content="Updated")).status_code == 202
    assert c.post(path, json=body, headers=headers).json() == first
    assert len(c.get(path).json()["items"]) == 2
