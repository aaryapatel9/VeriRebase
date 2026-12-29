import json
import unicodedata
from datetime import UTC
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from redis import Redis, RedisError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from apps.api.db import broker, digest, engine, uid
from apps.worker.outbox import notify
from migrations.schema_001 import jobs, keys, projects, requests, sources, versions
from migrations.schema_002 import analysis, chunks
from migrations.schema_003 import events, passages
from migrations.schema_004 import authority, runs, withdrawals
from packages.core.passages import split_version

app = FastAPI(title="VeriRebase", version="0.1.0-dev")


def error(status, code):
    return JSONResponse(
        {
            "error": {
                "code": code,
                "message": code.replace("_", " ").capitalize(),
                "request_id": uid(),
            }
        },
        status_code=status,
    )


@app.exception_handler(HTTPException)
def http_error(_, exc):
    return error(exc.status_code, exc.detail)


@app.exception_handler(RequestValidationError)
def invalid(_, exc):
    return error(422, "INVALID_INPUT")


@app.exception_handler(IntegrityError)
def conflict(_, exc):
    return error(409, "RESOURCE_CONFLICT")


@app.exception_handler(SQLAlchemyError)
def unavailable(_, exc):
    return error(503, "DATABASE_UNAVAILABLE")


@app.get("/v1/health/live")
def live():
    return {"status": "live"}


@app.get("/v1/health/ready")
def ready():
    with engine.connect() as conn:
        conn.execute(select(runs.c.id).limit(1))
    if broker:
        try:
            Redis.from_url(broker, socket_connect_timeout=2, socket_timeout=2).ping()
        except RedisError:
            return error(503, "BROKER_UNAVAILABLE")
    return {"status": "ready"}


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=200000)
    content_type: Literal["text/plain", "text/markdown"] = "text/plain"
    effective_from: AwareDatetime | None = None
    change_intent: Literal[
        "unknown", "prospective_update", "retroactive_correction"
    ] = "unknown"
    scope: dict[str, str] = Field(default_factory=dict, max_length=32)

    @field_validator("*")
    @classmethod
    def valid(cls, value):
        if isinstance(value, str) and (not value.strip() or "\x00" in value):
            raise ValueError("Invalid text")
        if isinstance(value, dict) and (
            len(json.dumps(value)) > 8192
            or any("\x00" in k + v for k, v in value.items())
        ):
            raise ValueError("Invalid scope")
        return value


class Register(Document):
    authority_rank: int | None = Field(
        None, ge=1, le=1000, exclude_if=lambda x: x is None
    )
    title: str = Field(min_length=1, max_length=200)
    external_id: str = Field(min_length=1, max_length=200)


class Revision(Document):
    expected_previous_version_id: UUID


class Withdrawal(Revision):
    content: Literal["[Source withdrawn]"] = "[Source withdrawn]"


def authorize(conn, request, scope="read"):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    principal = conn.execute(
        select(keys).where(
            keys.c.secret_hash == digest(token), keys.c.revoked_at.is_(None)
        )
    ).first()
    if scheme.lower() != "bearer" or not principal:
        raise HTTPException(401, "INVALID_KEY")
    if scope not in principal.scopes.split():
        raise HTTPException(403, "INSUFFICIENT_SCOPE")
    return principal.project_id


def find(conn, table, project, identifier):
    row = (
        conn.execute(
            select(table).where(
                table.c.project_id == project, table.c.id == str(identifier)
            )
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "NOT_FOUND")
    return row


def write(request, body, key, operation):
    with engine.begin() as conn:
        project = authorize(conn, request, "write")
        # Serialize project mutations, including concurrent idempotent retries.
        conn.execute(
            select(projects.c.id).where(projects.c.id == project).with_for_update()
        )
        fingerprint = digest(json.dumps(body.model_dump(mode="json"), sort_keys=True))
        identity = {"project_id": project, "route": request.url.path, "key": key}
        if key:
            previous = conn.execute(select(requests).filter_by(**identity)).first()
            if previous:
                if previous.fingerprint != fingerprint:
                    raise HTTPException(409, "IDEMPOTENCY_CONFLICT")
                return previous.response

        def remember(response):
            if key:
                conn.execute(
                    requests.insert().values(
                        id=uid(), **identity, fingerprint=fingerprint, response=response
                    )
                )
            return response

        return remember(operation(conn, project, fingerprint))


def submit(
    request: Request, body: Register | Revision, key: str | None, source_id=None
):
    def insert(conn, project, fingerprint):
        nonlocal source_id
        version = uid()
        normalized = unicodedata.normalize(
            "NFC", body.content.replace("\r\n", "\n").replace("\r", "\n")
        )
        values = {
            "raw_content": body.content,
            "normalized_content": normalized,
            "content_hash": digest(normalized),
            "content_type": body.content_type,
            "scope": body.scope,
            "change_intent": body.change_intent,
            "effective_from": body.effective_from.astimezone(UTC)
            if body.effective_from
            else None,
        }
        job = None
        if isinstance(body, Register):
            source_id = uid()
            revision = 1
            conn.execute(
                sources.insert().values(
                    id=source_id,
                    project_id=project,
                    title=body.title,
                    external_id=body.external_id,
                    current_version_id=version,
                )
            )
            if body.authority_rank is not None:
                conn.execute(
                    authority.insert().values(
                        id=uid(),
                        project_id=project,
                        source_id=source_id,
                        rank=body.authority_rank,
                    )
                )
        else:
            source = find(conn, sources, project, source_id)
            old = source["current_version_id"]
            if old != str(body.expected_previous_version_id):
                raise HTTPException(409, "SOURCE_VERSION_CONFLICT")
            current = find(conn, versions, project, old)
            prior = dict(current)
            if prior["effective_from"] and not prior["effective_from"].tzinfo:
                prior["effective_from"] = prior["effective_from"].replace(tzinfo=UTC)
            withdrawn = bool(
                conn.scalar(
                    select(withdrawals.c.id).filter_by(
                        project_id=project, version_id=old
                    )
                )
            )
            if isinstance(body, Withdrawal):
                values["scope"] = prior["scope"]
                values["content_type"] = prior["content_type"]
            if withdrawn == isinstance(body, Withdrawal) and all(
                prior[k] == v for k, v in values.items()
            ):
                return {
                    "source_id": source_id,
                    "version_id": old,
                    "revision": current["revision"],
                    "status": "unchanged",
                }
            revision = current["revision"] + 1
            changed = conn.execute(
                sources.update()
                .where(
                    sources.c.id == source_id,
                    sources.c.project_id == project,
                    sources.c.current_version_id == old,
                )
                .values(current_version_id=version)
            )
            if changed.rowcount != 1:
                raise HTTPException(409, "SOURCE_VERSION_CONFLICT")
            job = uid()
        conn.execute(
            versions.insert().values(
                id=version,
                project_id=project,
                source_id=source_id,
                revision=revision,
                **values,
            )
        )
        result = {
            "source_id": source_id,
            "version_id": version,
            "revision": revision,
            "status": "registered" if not job else "queued",
        }
        conn.execute(
            chunks.insert(),
            list(
                split_version(
                    {
                        "id": version,
                        "project_id": project,
                        "source_id": source_id,
                        **values,
                    }
                )
            ),
        )
        if job:
            if isinstance(body, Withdrawal):
                conn.execute(
                    withdrawals.insert().values(
                        id=uid(),
                        project_id=project,
                        source_id=source_id,
                        version_id=version,
                    )
                )
            conn.execute(
                jobs.insert().values(
                    id=job,
                    project_id=project,
                    source_id=source_id,
                    old_version_id=old,
                    new_version_id=version,
                    state="queued",
                )
            )
            conn.execute(
                events.insert().values(
                    id=job,
                    project_id=project,
                    source_id=source_id,
                    old_version_id=old,
                    new_version_id=version,
                    type="revision",
                    status="queued",
                    attempts=0,
                    backfill=False,
                )
            )
            notify(conn, project, "change", job)
            result["job_id"] = job
        return result

    return write(request, body, key, insert)


@app.post("/v1/sources", status_code=201)
def register(
    request: Request,
    body: Register,
    idempotency_key: str | None = Header(None, min_length=1, max_length=128),
):
    return submit(request, body, idempotency_key)


@app.post("/v1/sources/{source_id}/versions", status_code=202)
def revise(
    request: Request,
    source_id: UUID,
    body: Revision,
    idempotency_key: str | None = Header(None, min_length=1, max_length=128),
):
    return submit(request, body, idempotency_key, str(source_id))


@app.post("/v1/sources/{source_id}/withdraw", status_code=202)
def withdraw(
    request: Request,
    source_id: UUID,
    body: Withdrawal,
    idempotency_key: str | None = Header(None, min_length=1, max_length=128),
):
    return submit(request, body, idempotency_key, str(source_id))


def page(conn, query, column, cursor, limit):
    if cursor is not None:
        query = query.where(column < cursor)
    rows = [
        dict(r)
        for r in conn.execute(query.order_by(column.desc()).limit(limit + 1)).mappings()
    ]
    for row in rows:
        for field in ("created_at", "effective_from", "delivered_at"):
            if row.get(field) and not row[field].tzinfo:
                row[field] = row[field].replace(tzinfo=UTC)
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1][column.name] if len(rows) > limit else None,
    }


@app.get("/v1/sources")
def listing(
    request: Request, cursor: UUID | None = None, limit: int = Query(25, ge=1, le=100)
):
    with engine.connect() as conn:
        project = authorize(conn, request)
        query = (
            select(
                sources,
                versions.c.revision,
                authority.c.rank.label("authority_rank"),
                withdrawals.c.id.is_not(None).label("withdrawn"),
            )
            .join(versions, sources.c.current_version_id == versions.c.id)
            .outerjoin(authority, sources.c.id == authority.c.source_id)
            .outerjoin(withdrawals, versions.c.id == withdrawals.c.version_id)
            .where(sources.c.project_id == project, versions.c.project_id == project)
        )
        return page(conn, query, sources.c.id, str(cursor) if cursor else None, limit)


@app.get("/v1/sources/{source_id}/versions")
def history(
    request: Request,
    source_id: UUID,
    cursor: int | None = Query(None, ge=1, le=2147483647),
    limit: int = Query(25, ge=1, le=100),
):
    with engine.connect() as conn:
        project = authorize(conn, request)
        find(conn, sources, project, source_id)
        query = (
            select(versions, withdrawals.c.id.is_not(None).label("withdrawn"))
            .outerjoin(withdrawals, versions.c.id == withdrawals.c.version_id)
            .where(
                versions.c.source_id == str(source_id), versions.c.project_id == project
            )
        )
        return page(conn, query, versions.c.revision, cursor, limit)


@app.get("/v1/sources/{source_id}/changes")
def changes(
    request: Request,
    source_id: UUID,
    revision: int | None = Query(None, ge=2, le=2147483647),
    cursor: int | None = Query(None, ge=1, le=2147483647),
    limit: int = Query(5, ge=1, le=20),
    offset: int = Query(0, ge=0, le=10000),
):
    """Newest revision pairs first. Use revision and offset to page a single large pair."""
    with engine.connect() as conn:
        project = authorize(conn, request)
        find(conn, sources, project, source_id)
        query = (
            select(events, versions.c.revision)
            .join(versions, events.c.new_version_id == versions.c.id)
            .where(
                events.c.project_id == project,
                events.c.source_id == str(source_id),
                versions.c.project_id == project,
            )
        )
        if revision is not None:
            query = query.where(versions.c.revision == revision)
        result = page(conn, query, versions.c.revision, cursor, limit)
        for event in result["items"]:
            event["impact_job_id"] = conn.scalar(
                select(runs.c.id)
                .filter_by(project_id=project, change_event_id=event["id"])
                .order_by(runs.c.revision.desc())
                .limit(1)
            )
            rows = (
                conn.execute(
                    select(passages)
                    .where(
                        passages.c.change_event_id == event["id"],
                        passages.c.project_id == project,
                        passages.c.ordinal >= offset,
                    )
                    .order_by(passages.c.ordinal)
                    .limit(101)
                )
                .mappings()
                .all()
            )
            event["passages"] = [dict(r) for r in rows[:100]]
            event["next_offset"] = offset + 100 if len(rows) > 100 else None
        return result


@app.get("/v1/jobs/{job_id}")
def status(request: Request, job_id: UUID):
    with engine.connect() as conn:
        project = authorize(conn, request)
        impact_job = (
            conn.execute(select(runs).filter_by(project_id=project, id=str(job_id)))
            .mappings()
            .first()
        )
        if impact_job:
            return dict(impact_job)
        answer_job = (
            conn.execute(
                select(analysis).where(
                    analysis.c.project_id == project, analysis.c.id == str(job_id)
                )
            )
            .mappings()
            .first()
        )
        return dict(answer_job or find(conn, jobs, project, job_id))


from apps.api.answers import routes  # noqa: E402
from apps.api.impacts import router as impact_routes  # noqa: E402

app.include_router(routes)
app.include_router(impact_routes)
