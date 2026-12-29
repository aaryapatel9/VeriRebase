from uuid import uuid4

from apps.api.db import issue_key

route = "/v1/answers"
body = {
    "external_answer_id": "a1",
    "question": "Why?",
    "answer": "🌿 Café.\r\n30 days.",
    "delivered_at": "2026-01-01T10:00:00+02:00",
}


def register(c):
    source = c.post(
        "/v1/sources",
        json={
            "title": "Policy",
            "external_id": "policy",
            "content": "Cafe\u0301.\r\n\r\n30 days.",
        },
    ).json()
    path = f"/v1/sources/{source['source_id']}/versions/{source['version_id']}/chunks"
    parts = c.get(path).json()["items"]
    assert [(x["text"], x["start_offset"]) for x in parts] == [
        ("Café.", 0),
        ("30 days.", 7),
    ]
    return source, parts


def test_record(api):
    c, e, p = api
    source, parts = register(c)
    ref = {
        "version_id": source["version_id"],
        "chunk_id": parts[1]["id"],
        "kind": "retrieved",
    }
    data = dict(body, sources=[ref])
    h = {"Idempotency-Key": "one"}
    result = c.post(route, json=data, headers=h)
    assert result.status_code == 202
    assert (
        c.post(route, json=data, headers=h).json()
        == c.post(route, json=data).json()
        == result.json()
    )
    assert c.post(route, json=dict(data, answer="changed")).status_code == 409
    assert (
        c.post(route, json=dict(data, external_answer_id="a2"), headers=h).status_code
        == 409
    )
    path = route + "/" + result.json()["answer_id"]
    detail = c.get(path).json()
    assert detail["answer"] == body["answer"] and detail["sources"][0]["revision"] == 1
    assert c.get(path + "/claims").json() == {"items": []}
    assert (
        len(
            c.get(
                route,
                params={
                    "q": "CAF",
                    "source_id": source["source_id"],
                    "delivered_from": "2026-01-01T08:00:00Z",
                },
            ).json()["items"]
        )
        == 1
    )
    assert not c.get(route, params={"delivered_to": "2026-01-01T08:00:00Z"}).json()[
        "items"
    ]
    c.headers["authorization"] = "Bearer " + issue_key(e, p, "read")
    assert c.post(route, json=data).status_code == 403
    c.headers["authorization"] = "Bearer " + issue_key(e, str(uuid4()))
    for url in (path, path + "/claims", "/v1/jobs/" + result.json()["job_id"]):
        assert c.get(url).status_code == 404
    assert c.post(route, json=data).status_code == 404
    assert c.get(route).json()["items"] == []


def test_references(api):
    c, _, _ = api
    source, parts = register(c)
    ref = {
        "version_id": source["version_id"],
        "chunk_id": parts[0]["id"],
        "kind": "cited",
    }
    other = c.post(
        "/v1/sources",
        json={"title": "Other", "external_id": "other", "content": "Other"},
    ).json()
    assert (
        c.post(
            route, json=dict(body, sources=[dict(ref, version_id=other["version_id"])])
        ).status_code
        == 404
    )
    for changes in (
        {"question": None},
        {"sources": [ref, ref]},
        {"answer": " "},
        {"delivered_at": "2026-01-01"},
        {"sources": [dict(ref, kind="verified_support")]},
    ):
        assert c.post(route, json=body | changes).status_code == 422
    assert (
        c.post(route, json=dict(body, question=None, context_ref="opaque")).json()[
            "status"
        ]
        == "untracked_evidence"
    )
