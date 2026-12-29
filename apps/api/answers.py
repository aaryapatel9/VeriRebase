from datetime import UTC
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import or_, select

from apps.api import main
from apps.api.db import uid
from apps.worker.outbox import notify
from migrations.schema_001 import sources, versions
from migrations.schema_002 import analysis, answers, chunks, claims, evidence, refs
from migrations.schema_004 import withdrawals

routes = APIRouter(prefix="/v1")
Identifier = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version_id: UUID
    chunk_id: UUID | None = None
    kind: Literal["retrieved", "cited"]


class Delivered(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_answer_id: Identifier
    user_ref: Identifier | None = None
    question: str | None = Field(None, max_length=8192, pattern=r"\S")
    context_ref: Identifier | None = None
    answer: str = Field(min_length=1, max_length=16000, pattern=r"\S")
    delivered_at: AwareDatetime
    model_ref: Identifier | None = None
    prompt_ref: Identifier | None = None
    knowledge_scope: dict[Identifier, Identifier] = Field(
        default_factory=dict, max_length=32
    )
    sources: list[Reference] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def validate_record(self):
        if not (self.question or self.context_ref):
            raise ValueError("Question or context reference required")
        if (
            len(set(self.sources)) != len(self.sources)
            or "\\u0000" in self.model_dump_json()
        ):
            raise ValueError("Invalid reference or text")
        self.delivered_at = self.delivered_at.astimezone(UTC)
        return self


@routes.get("/sources/{source_id}/versions/{version_id}/chunks")
def passages(request: Request, source_id: UUID, version_id: UUID):
    with main.engine.connect() as conn:
        project = main.authorize(conn, request)
        version = main.find(conn, versions, project, version_id)
        if version["source_id"] != str(source_id):
            raise HTTPException(404, "NOT_FOUND")
        return {
            "items": conn.execute(
                select(chunks)
                .filter_by(project_id=project, version_id=str(version_id))
                .order_by(chunks.c.ordinal)
            )
            .mappings()
            .all()
        }


@routes.post("/answers", status_code=202)
def track(
    request: Request,
    body: Delivered,
    idempotency_key: str | None = Header(None, min_length=1, max_length=128),
):
    def insert(conn, project, fingerprint):
        old = conn.execute(
            select(answers).filter_by(
                project_id=project, external_answer_id=body.external_answer_id
            )
        ).first()
        status = "queued" if body.sources else "untracked_evidence"
        if old:
            if old.fingerprint != fingerprint:
                raise HTTPException(409, "ANSWER_CONFLICT")
            job = conn.execute(
                select(analysis.c.id).filter_by(answer_id=old.id, project_id=project)
            ).scalar_one()
            return {"answer_id": old.id, "job_id": job, "status": status}
        identifier, job = uid(), uid()
        conn.execute(
            answers.insert().values(
                id=identifier,
                project_id=project,
                status=status,
                fingerprint=fingerprint,
                **body.model_dump(exclude={"sources"}),
            )
        )
        for ref in body.sources:
            version = main.find(conn, versions, project, ref.version_id)
            if conn.scalar(
                select(withdrawals.c.id).filter_by(
                    project_id=project, version_id=version["id"]
                )
            ):
                raise HTTPException(422, "WITHDRAWN_VERSION")
            if (
                ref.chunk_id
                and main.find(conn, chunks, project, ref.chunk_id)["version_id"]
                != version["id"]
            ):
                raise HTTPException(404, "NOT_FOUND")
            conn.execute(
                refs.insert().values(
                    id=uid(),
                    project_id=project,
                    answer_id=identifier,
                    source_id=version["source_id"],
                    **ref.model_dump(mode="json"),
                )
            )
        conn.execute(
            analysis.insert().values(
                id=job,
                project_id=project,
                answer_id=identifier,
                state="queued",
                attempts=0,
            )
        )
        notify(conn, project, "answer", job)
        return {"answer_id": identifier, "job_id": job, "status": status}

    return main.write(request, body, idempotency_key, insert)


@routes.get("/answers")
def listing(
    request: Request,
    q: str | None = Query(None, max_length=200),
    status: str | None = None,
    user_ref: str | None = None,
    source_id: UUID | None = None,
    delivered_from: AwareDatetime | None = None,
    delivered_to: AwareDatetime | None = None,
    cursor: UUID | None = None,
    limit: int = Query(25, ge=1, le=100),
):
    with main.engine.connect() as conn:
        project = main.authorize(conn, request)
        query = select(
            *[c for c in answers.c if c.name not in {"fingerprint", "project_id"}]
        ).where(answers.c.project_id == project)
        if q:
            query = query.where(
                or_(
                    *(
                        c.icontains(q, autoescape=True)
                        for c in (
                            answers.c.external_answer_id,
                            answers.c.question,
                            answers.c.answer,
                        )
                    )
                )
            )
        if status:
            query = query.where(answers.c.status == status)
        if user_ref:
            query = query.where(answers.c.user_ref == user_ref)
        if source_id:
            query = query.where(
                answers.c.id.in_(
                    select(refs.c.answer_id).filter_by(
                        project_id=project, source_id=str(source_id)
                    )
                )
            )
        if delivered_from:
            query = query.where(
                answers.c.delivered_at >= delivered_from.astimezone(UTC)
            )
        if delivered_to:
            query = query.where(answers.c.delivered_at < delivered_to.astimezone(UTC))
        return main.page(
            conn, query, answers.c.id, str(cursor) if cursor else None, limit
        )


@routes.get("/answers/{answer_id}")
def detail(request: Request, answer_id: UUID):
    with main.engine.connect() as conn:
        project = main.authorize(conn, request)
        row = dict(main.find(conn, answers, project, answer_id))
        row.pop("fingerprint")
        for field in ("created_at", "delivered_at"):
            if not row[field].tzinfo:
                row[field] = row[field].replace(tzinfo=UTC)
        query = (
            select(refs, versions.c.revision, sources.c.title)
            .join(versions, versions.c.id == refs.c.version_id)
            .join(sources, sources.c.id == refs.c.source_id)
            .where(
                refs.c.project_id == project,
                refs.c.answer_id == str(answer_id),
                versions.c.project_id == project,
                sources.c.project_id == project,
            )
        )
        row["sources"] = conn.execute(query).mappings().all()
        row["job"] = (
            conn.execute(
                select(analysis).filter_by(project_id=project, answer_id=str(answer_id))
            )
            .mappings()
            .one()
        )
        return row


@routes.get("/answers/{answer_id}/claims")
def extracted(request: Request, answer_id: UUID):
    with main.engine.connect() as conn:
        project = main.authorize(conn, request)
        main.find(conn, answers, project, answer_id)
        items: list[dict] = [
            dict(c, evidence=[])
            for c in conn.execute(
                select(claims)
                .filter_by(project_id=project, answer_id=str(answer_id))
                .order_by(claims.c.start_offset)
            ).mappings()
        ]
        by_id = {c["id"]: c for c in items}
        for item in conn.execute(
            select(evidence).where(
                evidence.c.project_id == project, evidence.c.claim_id.in_(by_id.keys())
            )
        ).mappings():
            by_id[item["claim_id"]]["evidence"].append(dict(item))
        return {"items": items}
