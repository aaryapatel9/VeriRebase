"""Short transactions reserve and publish work. A lease fences stale workers."""

import os
import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select

from apps.api.db import uid
from apps.worker.outbox import late_claims, lock_project
from migrations.schema_001 import versions
from migrations.schema_002 import analysis, answers, chunks, claims, evidence, refs
from packages.core.evidence import analyze
from packages.core.extract import configured, extract
from packages.core.inference import load_models


def reserve(db, job_id):
    now = datetime.now(UTC)
    with db.begin() as conn:
        query = select(analysis).where(
            analysis.c.state.in_(["queued", "running"]),
            or_(analysis.c.lease_until.is_(None), analysis.c.lease_until <= now),
        )
        if job_id:
            query = query.where(analysis.c.id == job_id)
        job = (
            conn.execute(
                query.order_by(analysis.c.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            .mappings()
            .first()
        )
        if not job:
            return None
        conn.execute(
            analysis.update()
            .where(analysis.c.id == job["id"])
            .values(
                state="running",
                attempts=job["attempts"] + 1,
                lease_until=now + timedelta(minutes=5),
            )
        )
        return job


def inputs(db, job):
    project = job["project_id"]
    with db.connect() as conn:
        answer = (
            conn.execute(
                select(answers).filter_by(project_id=project, id=job["answer_id"])
            )
            .mappings()
            .one()
        )
        references = (
            conn.execute(
                select(refs).filter_by(project_id=project, answer_id=answer["id"])
            )
            .mappings()
            .all()
        )
        document_ids = {r["version_id"] for r in references if not r["chunk_id"]}
        explicit = {r["chunk_id"] for r in references if r["chunk_id"]}
        # Read back the original substring independently of the chunk text.
        quote = func.substr(
            versions.c.normalized_content,
            chunks.c.start_offset + 1,
            chunks.c.end_offset - chunks.c.start_offset,
        ).label("quote")
        query = (
            select(chunks, quote)
            .join(versions, chunks.c.version_id == versions.c.id)
            .where(
                versions.c.project_id == project,
                chunks.c.project_id == project,
                or_(chunks.c.id.in_(explicit), chunks.c.version_id.in_(document_ids)),
            )
            .order_by(
                chunks.c.id.in_(explicit).desc(), chunks.c.version_id, chunks.c.ordinal
            )
            .limit(129)
        )
        rows = conn.execute(query).mappings().all()
        limits = []
        if document_ids:
            limits.append("DOCUMENT_REFERENCE")
        if not references:
            limits.append("NO_REFERENCES")
        if not answer["question"]:
            limits.append("CONTEXT_ONLY")
        if len(rows) > 128:
            limits.append("PASSAGE_LIMIT")
        return answer["answer"], rows[:128], limits


def finish(db, job, items, meta, state):
    with db.begin() as conn:
        lock_project(conn, job["project_id"])
        target = analysis.update().where(
            analysis.c.id == job["id"],
            analysis.c.project_id == job["project_id"],
            analysis.c.state == "running",
            analysis.c.attempts == job["attempts"] + 1,
        )
        if state == "queued":
            delay = timedelta(seconds=2 ** (job["attempts"] + 1) + random.random())
            conn.execute(
                target.values(
                    state=state, lease_until=datetime.now(UTC) + delay, result=meta
                )
            )
            return
        if not conn.execute(
            target.values(state=state, lease_until=None, result=meta)
        ).rowcount:
            return
        project = job["project_id"]
        for item in items:
            claim = uid()
            links = item.pop("evidence")
            conn.execute(
                claims.insert().values(
                    id=claim, project_id=project, answer_id=job["answer_id"], **item
                )
            )
            if links:
                conn.execute(
                    evidence.insert(),
                    [
                        dict(link, id=uid(), project_id=project, claim_id=claim)
                        for link in links
                    ],
                )
        status = (
            "untracked_evidence"
            if "NO_REFERENCES" in meta.get("limitations", [])
            else state
        )
        if items:
            late_claims(conn, project, job["answer_id"])
        conn.execute(
            answers.update()
            .where(answers.c.id == job["answer_id"], answers.c.project_id == project)
            .values(status=status)
        )


def process_answer(db, *, job_id=None, provider=None, model=None):
    job = reserve(db, job_id)
    if not job:
        return False
    if job["attempts"] >= 3:
        finish(db, job, [], {"error_code": "LEASE_EXHAUSTED"}, "failed")
        return True
    try:
        answer, passages, limits = inputs(db, job)
        items, meta = extract(answer, provider or configured())
        meta["limitations"].extend(limits)
        root = os.getenv("VR_MODELS")
        if root and model is None:
            try:
                model = load_models(root)
            except Exception:  # noqa: BLE001 - model load failures must not promote evidence
                meta["limitations"].append("MODELS_UNAVAILABLE")
                for item in items:
                    item["extraction_status"] = "candidate_only"
        analyze(
            items,
            passages,
            meta,
            model,
            max(1, min(10, int(os.getenv("VR_TOP_K", "10")))),
        )
        finish(db, job, items, meta, "partial" if meta["limitations"] else "completed")
    except Exception:  # noqa: BLE001 - never persist exception data containing customer text
        finish(
            db,
            job,
            [],
            {"error_code": "ANALYSIS_ERROR"},
            "failed" if job["attempts"] >= 2 else "queued",
        )
    return True
