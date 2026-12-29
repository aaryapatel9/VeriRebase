"""Lease one pinned revision pair, then publish all rows in one transaction."""

import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select

from apps.api.db import uid
from apps.worker.outbox import lock_project, schedule
from migrations.schema_001 import jobs, versions
from migrations.schema_002 import chunks
from migrations.schema_003 import events, passages
from packages.core.changes import Advisor, Settings, compare_passages
from packages.core.diff import ChangeDetector, compare
from packages.core.inference import load_models


def reserve(db, job_id):
    now = datetime.now(UTC)
    with db.begin() as conn:
        query = select(events).where(
            events.c.status.in_(["queued", "running"]),
            or_(events.c.lease_until.is_(None), events.c.lease_until <= now),
        )
        if job_id:
            query = query.where(events.c.id == job_id)
        row = (
            conn.execute(
                query.order_by(events.c.backfill, events.c.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            .mappings()
            .first()
        )
        if row:
            conn.execute(
                events.update()
                .where(events.c.id == row["id"])
                .values(
                    status="running",
                    attempts=row["attempts"] + 1,
                    lease_until=now + timedelta(minutes=5),
                )
            )
        return row


def read(conn, event, side):
    ids = {"project_id": event["project_id"], "source_id": event["source_id"]}
    version_id = event[side + "_version_id"]
    version = (
        conn.execute(select(versions).filter_by(**ids, id=version_id)).mappings().one()
    )
    parts = (
        conn.execute(
            select(chunks)
            .filter_by(**ids, version_id=version_id)
            .order_by(chunks.c.ordinal)
        )
        .mappings()
        .all()
    )
    if not parts or any(
        p["text"] != version["normalized_content"][p["start_offset"] : p["end_offset"]]
        for p in parts
    ):
        raise ValueError("Invalid chunk")
    return version, parts


def analyze(db, event, detector):
    with db.connect() as conn:
        old, left = read(conn, event, "old")
        new, right = read(conn, event, "new")
    legacy = detector(old["normalized_content"], new["normalized_content"])
    fields = ("scope", "content_type", "effective_from", "change_intent")
    metadata = {
        key: {"old": old[key], "new": new[key]}
        for key in fields
        if old[key] != new[key]
    }
    if "effective_from" in metadata:
        for k, v in metadata["effective_from"].items():
            if v:
                metadata["effective_from"][k] = (
                    v if v.tzinfo else v.replace(tzinfo=UTC)
                ).isoformat()
    model = advisor = None
    unavailable = False
    if not event["backfill"]:
        if root := os.getenv("VR_MODELS"):
            try:
                model = load_models(root)
            except Exception:  # noqa: BLE001 - keep deterministic results on inference setup failure
                unavailable = True
        if (
            os.getenv("VR_CHANGE_LLM") == "1"
            and os.getenv("VR_LLM_URL")
            and os.getenv("VR_LLM_MODEL")
        ):
            advisor = Advisor(
                os.environ["VR_LLM_URL"],
                os.environ["VR_LLM_MODEL"],
                os.getenv("VR_LLM_KEY", ""),
            )
    config = Settings.configured()
    try:
        result = compare_passages(
            left,
            right,
            metadata=metadata,
            model=model,
            advisor=advisor,
            settings=config,
        )
    except Exception:  # noqa: BLE001 - isolate runtime inference errors from revision storage
        if model is None:
            raise
        unavailable = True
        result = compare_passages(left, right, metadata=metadata, settings=config)
    if unavailable:
        result["limitations"].append("MODELS_UNAVAILABLE")
    result.update(old_revision=old["revision"], new_revision=new["revision"])
    rows = result.pop("passages")
    return legacy, result, rows


def publish(db, event, legacy, summary, rows):
    project = event["project_id"]
    identifier = event["id"]
    status = "failed" if "error_code" in summary else "completed"
    kind = (
        "metadata_only"
        if not legacy.get("added")
        and not legacy.get("removed")
        and "metadata_only" in summary.get("counts", {})
        and legacy.get("kind") == "metadata"
        else "revision"
    )
    with db.begin() as conn:
        lock_project(conn, project)
        changed = conn.execute(
            events.update()
            .where(
                events.c.project_id == project,
                events.c.id == identifier,
                events.c.status == "running",
                events.c.attempts == event["attempts"] + 1,
            )
            .values(status=status, summary=summary, type=kind, lease_until=None)
        )
        if not changed.rowcount:
            return
        if rows:
            conn.execute(
                passages.insert(),
                [
                    {
                        "id": uid(),
                        "change_event_id": identifier,
                        "project_id": project,
                        "ordinal": n,
                        "old_chunk_id": (row["old"] or {}).get("chunk_id"),
                        "new_chunk_id": (row["new"] or {}).get("chunk_id"),
                        **row,
                    }
                    for n, row in enumerate(rows)
                ],
            )
        if status == "completed":
            summary["impact_job_id"] = schedule(conn, project, identifier)
        target = jobs.update().where(
            jobs.c.project_id == project, jobs.c.id == identifier
        )
        if event["backfill"] and status == "failed":
            target = target.where(jobs.c.state != "completed")
        conn.execute(
            target.values(
                state=status,
                result={
                    **legacy,
                    **(
                        {"error_code": summary["error_code"]}
                        if status == "failed"
                        else {}
                    ),
                    "change_event_id": identifier,
                    "comparison": summary,
                    "impact_job_id": summary.get("impact_job_id"),
                },
            )
        )


def process(db, detector: ChangeDetector = compare, *, job_id=None):
    event = reserve(db, job_id)
    if not event:
        return False
    try:
        if event["attempts"] >= 3:
            raise RuntimeError("Abandoned job")
        legacy, summary, rows = analyze(db, event, detector)
    except OverflowError:
        legacy, summary, rows = {}, {"error_code": "PASSAGE_LIMIT"}, []
    except Exception:  # noqa: BLE001 - quarantine worker errors without exposing sources
        legacy, summary, rows = {}, {"error_code": "DIFF_FAILED"}, []
    publish(db, event, legacy, summary, rows)
    return True
