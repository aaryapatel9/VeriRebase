"""Project-bound impact queries. Review and delivery are deliberately separate."""

from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from apps.api import main
from apps.worker.outbox import schedule
from migrations.schema_002 import answers, claims
from migrations.schema_003 import events
from migrations.schema_004 import impacts, runs
from packages.core.impact import VERDICTS

router = APIRouter(prefix="/v1")


class Reanalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change_event_id: UUID


@router.post("/analysis/jobs", status_code=202)
def queue(
    request: Request,
    body: Reanalysis,
    idempotency_key: str | None = Header(None, min_length=1, max_length=128),
):
    def create(conn, project, fingerprint):
        event = main.find(conn, events, project, body.change_event_id)
        if event["status"] != "completed":
            raise HTTPException(409, "COMPARISON_NOT_READY")
        active = conn.scalar(
            select(func.count())
            .select_from(runs)
            .where(
                runs.c.project_id == project,
                runs.c.state.in_(["running", "queued"]),
                runs.c.revision > 1,
            )
        )
        if active >= 5:
            raise HTTPException(429, "ANALYSIS_QUEUE_FULL")
        last = conn.execute(
            select(runs)
            .filter_by(project_id=project, change_event_id=event["id"])
            .order_by(runs.c.revision.desc())
            .limit(1)
        ).first()
        if last and last.state in {"queued", "running"}:
            raise HTTPException(409, "ANALYSIS_PENDING")
        revision = last.revision + 1 if last else 1
        return {
            "job_id": schedule(conn, project, event["id"], revision),
            "revision": revision,
            "status": "queued",
        }

    return main.write(request, body, idempotency_key, create)


def joined(project, detail=False):
    columns = (
        list(impacts.c)
        if detail
        else [
            impacts.c[k]
            for k in (
                "id",
                "claim_id",
                "job_id",
                "change_event_id",
                "verdict",
                "candidate_reason",
                "algorithm_version",
                "created_at",
            )
        ]
    )
    if detail:
        columns.extend(
            [
                answers.c.question,
                answers.c.answer,
                claims.c.start_offset,
                claims.c.end_offset,
                claims.c.occurrences,
            ]
        )
    return (
        select(
            *columns,
            claims.c.text.label("claim"),
            claims.c.answer_id,
            answers.c.external_answer_id,
            events.c.source_id,
        )
        .select_from(
            impacts.join(claims, claims.c.id == impacts.c.claim_id)
            .join(answers, answers.c.id == claims.c.answer_id)
            .join(events, events.c.id == impacts.c.change_event_id)
        )
        .where(
            impacts.c.project_id == project,
            claims.c.project_id == project,
            answers.c.project_id == project,
            events.c.project_id == project,
        )
    )


@router.get("/impacts")
def listing(
    request: Request,
    source_id: UUID | None = None,
    change_event_id: UUID | None = None,
    verdict: str | None = None,
    answer_id: UUID | None = None,
    job_id: UUID | None = None,
    cursor: UUID | None = None,
    limit: int = Query(25, ge=1, le=100),
):
    with main.engine.connect() as conn:
        project = main.authorize(conn, request)
        query = joined(project)
        for field, value in [
            (events.c.source_id, source_id),
            (impacts.c.change_event_id, change_event_id),
            (claims.c.answer_id, answer_id),
            (impacts.c.job_id, job_id),
        ]:
            if value:
                query = query.where(field == str(value))
        if verdict:
            if verdict not in VERDICTS:
                raise HTTPException(422, "INVALID_VERDICT")
            query = query.where(impacts.c.verdict == verdict)
        return main.page(
            conn, query, impacts.c.id, str(cursor) if cursor else None, limit
        )


@router.get("/impacts/{identifier}")
def detail(request: Request, identifier: UUID):
    with main.engine.connect() as conn:
        project = main.authorize(conn, request)
        row = (
            conn.execute(joined(project, True).where(impacts.c.id == str(identifier)))
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "NOT_FOUND")
        return dict(row)
