from datetime import UTC, datetime, timedelta
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, update

from apps.api import db
from apps.worker.changes import process, publish, reserve
from migrations.schema_001 import jobs, projects, sources, versions
from migrations.schema_002 import chunks
from migrations.schema_003 import events


def create(c):
    src = c.post(
        "/v1/sources",
        json={
            "title": "Limits",
            "external_id": "limits",
            "content": "# Limits\r\n\r\n🌿 Cafe\u0301 30 days.",
            "content_type": "text/markdown",
        },
    ).json()
    return "/v1/sources/" + src["source_id"], src


def revise(c, path, src, text, **options):
    payload = {
        "expected_previous_version_id": src["version_id"],
        "content": text,
        "content_type": "text/markdown",
        **options,
    }
    result = c.post(path + "/versions", json=payload)
    assert result.status_code == 202
    return result.json()


def test_exact_pair_and_history(api):
    c, engine, _ = api
    path, first = create(c)
    second = revise(c, path, first, "# Limits\n\n🌿 Café 15 days.")
    third = revise(
        c,
        path,
        second,
        "# Limits\n\n🌿 Café 15 days.",
        scope={"region": "US"},
        effective_from="2026-01-01T00:00:00Z",
    )
    url = path + "/changes"
    assert c.get(url).json()["items"][0]["status"] == "queued"
    for receipt in [third, second]:
        assert process(engine, job_id=receipt["job_id"])
        assert not process(engine, job_id=receipt["job_id"])
    page = c.get(url, params={"limit": 1}).json()
    latest = page["items"][0]
    assert latest["type"] == "metadata_only" and latest["revision"] == 3
    delta = latest["passages"][0]["signals"]["metadata"]
    assert delta["scope"]["new"] == {"region": "US"}
    assert delta["effective_from"]["new"] == "2026-01-01T00:00:00+00:00"
    (pair,) = c.get(url, params={"cursor": page["next_cursor"]}).json()["items"]
    assert pair["new_version_id"] == second["version_id"]
    assert pair["old_version_id"] == first["version_id"]
    row = next(x for x in pair["passages"] if x["kind"] == "modified")
    old = c.get(path + "/versions/" + first["version_id"] + "/chunks").json()["items"][
        1
    ]
    assert row["old_chunk_id"] == old["id"]
    assert (
        row["old"]["text"] == "🌿 Café 30 days."
        and row["new"]["text"] == "🌿 Café 15 days."
    )
    assert row["old"]["start_offset"] == 10
    c.headers["authorization"] = "Bearer " + db.issue_key(engine, str(uuid4()))
    assert c.get(url).status_code == 404
    c.headers.clear()
    assert c.get(url).status_code == 401


def test_lease_and_paging(api):
    c, engine, _ = api
    path, src = create(c)
    job = revise(c, path, src, "\n\n".join("Block " + str(n) for n in range(105)))[
        "job_id"
    ]
    old = reserve(engine, job)
    assert not process(engine, job_id=job)
    with engine.begin() as conn:
        conn.execute(
            update(events)
            .where(events.c.id == job)
            .values(lease_until=datetime.now(UTC) - timedelta(seconds=10))
        )
    assert process(engine, job_id=job)
    publish(engine, old, {}, {"error_code": "STALE"}, [])
    event = c.get(path + "/changes").json()["items"][0]
    assert event["status"] == "completed" and event["next_offset"] == 100
    more = c.get(path + "/changes?revision=2&offset=100").json()["items"][0]
    assert more["next_offset"] is None and more["passages"][0]["ordinal"] == 100


def test_error_redaction(api):
    c, engine, _ = api
    path, src = create(c)
    job = revise(c, path, src, "Private change")["job_id"]

    def fail(*args):
        raise RuntimeError("Private change")

    process(engine, fail, job_id=job)
    response = c.get(path + "/changes")
    assert "Private change" not in response.text
    assert response.json()["items"][0]["summary"] == {"error_code": "DIFF_FAILED"}


def test_legacy_migration(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/legacy.db")
    monkeypatch.setattr(db, "engine", engine)
    config = Config("alembic.ini")
    command.upgrade(config, "002")
    p, s, a, b, j = [str(uuid4()) for _ in range(5)]
    with engine.begin() as conn:
        conn.execute(projects.insert().values(id=p, name="test", slug="test"))
        conn.execute(
            sources.insert().values(
                id=s, current_version_id=b, project_id=p, title="Doc", external_id="d"
            )
        )
        for i, v in enumerate([a, b], 1):
            text = f"{i} day"
            conn.execute(
                versions.insert().values(
                    id=v,
                    project_id=p,
                    source_id=s,
                    raw_content=text,
                    normalized_content=text,
                    content_type="text/plain",
                    content_hash="fixture",
                    revision=i,
                    scope={},
                    change_intent="unknown",
                )
            )
            conn.execute(
                chunks.insert().values(
                    id=str(uuid4()),
                    source_id=s,
                    project_id=p,
                    version_id=v,
                    ordinal=0,
                    start_offset=0,
                    end_offset=len(text),
                    text=text,
                    fingerprint="test",
                )
            )
        conn.execute(
            jobs.insert().values(
                id=j,
                project_id=p,
                source_id=s,
                old_version_id=a,
                new_version_id=b,
                state="completed",
            )
        )
    monkeypatch.setenv("VR_MODELS", "missing")
    command.upgrade(config, "head")
    assert process(engine, job_id=j)
    with engine.connect() as conn:
        row = conn.execute(select(events)).one()
        assert (
            row.backfill
            and row.summary["limitations"] == []
            and row.summary["counts"] == {"modified": 1}
        )
    command.downgrade(config, "002")
    with engine.connect() as conn:
        assert conn.scalar(select(sources.c.current_version_id)) == b
    engine.dispose()
