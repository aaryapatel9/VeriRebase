"""Write job notifications with domain updates. At-least-once delivery by design."""

import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, true

from apps.api.db import uid
from migrations.schema_001 import projects, versions
from migrations.schema_002 import refs
from migrations.schema_003 import events
from migrations.schema_004 import outbox, runs


def lock_project(conn, project):
    conn.execute(
        select(projects.c.id).where(projects.c.id == project).with_for_update()
    )


def notify(conn, project, kind, job):
    conn.execute(
        outbox.insert().values(
            id=uid(), project_id=project, event_type=kind, resource_id=job, attempts=0
        )
    )


def schedule(conn, project, event_id, revision=1):
    identifier = uid()
    conn.execute(
        runs.insert().values(
            id=identifier,
            project_id=project,
            change_event_id=event_id,
            revision=revision,
            attempts=0,
            refresh=False,
            state="queued",
        )
    )
    notify(conn, project, "impact", identifier)
    return identifier


def late_claims(conn, project, answer_id):
    # Serialized with change publication. Only revisit changes after the referenced revision.
    old = versions.alias("original")
    new = versions.alias("target")
    relevant = (
        select(events.c.id)
        .select_from(
            refs.join(old, refs.c.version_id == old.c.id)
            .join(events, events.c.source_id == refs.c.source_id)
            .join(new, events.c.new_version_id == new.c.id)
        )
        .where(
            refs.c.project_id == project,
            refs.c.answer_id == answer_id,
            events.c.project_id == project,
            events.c.status == "completed",
            new.c.revision > old.c.revision,
        )
    )
    other = runs.alias("other")
    latest = (
        select(func.max(other.c.revision))
        .where(
            other.c.project_id == project,
            other.c.change_event_id == runs.c.change_event_id,
        )
        .scalar_subquery()
    )
    jobs = conn.execute(
        select(runs)
        .where(
            runs.c.project_id == project,
            runs.c.change_event_id.in_(relevant),
            runs.c.revision == latest,
        )
        .with_for_update()
    ).all()
    for job in jobs:
        target = runs.update().where(runs.c.id == job.id)
        if job.state == "running":
            conn.execute(target.values(refresh=True))
        elif job.state in {"completed", "partial"}:
            conn.execute(target.values(state="queued", attempts=0, lease_until=None))
            notify(conn, project, "impact", job.id)


def dispatch(db, send, limit=20, *, project=None):
    """Never mark work published before broker acknowledgement. Sweeps recover lost messages."""
    sent = 0
    for _ in range(limit):
        now = datetime.now(UTC)
        with db.begin() as conn:
            row = conn.execute(
                select(outbox)
                .where(
                    outbox.c.published_at.is_(None),
                    outbox.c.project_id == project if project else true(),
                    or_(outbox.c.retry_at.is_(None), outbox.c.retry_at <= now),
                )
                .order_by(outbox.c.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if not row:
                break
            target = (
                outbox.update()
                .where(outbox.c.id == row.id)
                .values(attempts=row.attempts + 1)
            )
            try:
                send(row.event_type, row.resource_id)
            except Exception:  # noqa: BLE001 - broker error details may include credentials
                delay = min(300, 2 ** min(row.attempts, 9)) + random.random()
                conn.execute(target.values(retry_at=now + timedelta(seconds=delay)))
                break
            conn.execute(target.values(published_at=now, retry_at=None))
            sent += 1
    return sent
