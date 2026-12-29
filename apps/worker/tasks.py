from celery import Celery
from sqlalchemy import select

from apps.api.db import broker, engine
from apps.worker.answers import process_answer
from migrations.schema_001 import jobs, versions
from packages.core.diff import ChangeDetector, compare

app = Celery("verirebase", broker=broker)
app.conf.beat_schedule = {
    "check-queue": {"task": "drain", "schedule": 3.0, "options": {"expires": 5}}
}


def process(db, detector: ChangeDetector = compare, *, job_id=None):
    with db.begin() as conn:
        pending = select(jobs).where(jobs.c.state == "queued")
        if job_id:
            pending = pending.where(jobs.c.id == job_id)
        row = conn.execute(
            pending.order_by(jobs.c.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if not row:
            return False

        def read(identifier):
            return conn.execute(
                select(versions.c.normalized_content).where(
                    versions.c.id == identifier,
                    versions.c.project_id == row.project_id,
                    versions.c.source_id == row.source_id,
                )
            ).scalar_one()

        before, after = read(row.old_version_id), read(row.new_version_id)
        try:
            result = detector(before, after)
            state = "completed"
        except Exception:  # noqa: BLE001 - quarantine detector failure without leaking text
            result = {"error_code": "DIFF_FAILED"}
            state = "failed"
        conn.execute(
            jobs.update().where(jobs.c.id == row.id).values(state=state, result=result)
        )
        return True


@app.task(name="drain")
def drain():
    for _ in range(20):
        compared = process(engine)
        if not process_answer(engine) and not compared:
            break
