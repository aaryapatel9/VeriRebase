"""Synchronous client for the local VeriRebase API."""

import os
import time
from datetime import UTC, datetime
from typing import Any, Literal, NotRequired, Self, TypedDict
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from pydantic import BaseModel


class Source(BaseModel):
    source_id: str
    version_id: str
    revision: int
    status: str
    job_id: str | None = None


class Record(BaseModel):
    answer_id: str
    job_id: str
    status: str


class Reference(TypedDict):
    version_id: str
    kind: Literal["retrieved", "cited"]
    chunk_id: NotRequired[str | None]


class Passage(BaseModel):
    id: str
    version_id: str
    source_id: str
    text: str
    start_offset: int
    end_offset: int


class APIError(Exception):
    def __init__(self, status: int, code: str, request_id: str | None = None):
        self.status = status
        self.code = code
        self.request_id = request_id
        super().__init__(f"VeriRebase {status}: {code}")


class RecallClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        api_key: str | None = None,
        *,
        timeout: float = 10,
        transport: httpx.BaseTransport | None = None,
    ):
        token = api_key or os.environ["VERIREBASE_API_KEY"]
        self.client = httpx.Client(
            base_url=base_url.rstrip("/") + "/v1/",
            headers={"Authorization": "Bearer " + token},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            trust_env=False,
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _call(
        self, path: str, body: dict | None = None, key: str | None = None
    ) -> dict:
        headers = {"Idempotency-Key": key or str(uuid4())} if body is not None else {}
        for attempt in range(3):
            try:
                response = self.client.request(
                    "GET" if body is None else "POST", path, json=body, headers=headers
                )
            except (
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
            ):
                if attempt == 2:
                    raise APIError(0, "TRANSPORT_ERROR") from None
            else:
                if response.is_success:
                    return response.json()
                if (
                    response.status_code not in {408, 429, 500, 502, 503, 504}
                    or attempt == 2
                ):
                    try:
                        error = response.json()["error"]
                        raise APIError(
                            response.status_code, error["code"], error.get("request_id")
                        )
                    except (KeyError, TypeError, ValueError):
                        raise APIError(response.status_code, "HTTP_ERROR") from None
            time.sleep(0.15 * 2**attempt)
        raise AssertionError("unreachable")

    def register_source(
        self,
        *,
        external_id: str,
        title: str,
        content: str,
        idempotency_key: str | None = None,
        **metadata: Any,
    ) -> Source:
        return Source.model_validate(
            self._call(
                "sources",
                dict(external_id=external_id, title=title, content=content, **metadata),
                idempotency_key,
            )
        )

    def add_source_version(
        self,
        *,
        source_id: str,
        content: str,
        expected_previous_version_id: str,
        idempotency_key: str | None = None,
        **metadata: Any,
    ) -> Source:
        return Source.model_validate(
            self._call(
                f"sources/{source_id}/versions",
                dict(
                    content=content,
                    expected_previous_version_id=expected_previous_version_id,
                    **metadata,
                ),
                idempotency_key,
            )
        )

    def chunks(self, source_id: str, version_id: str) -> list[Passage]:
        result = self._call(f"sources/{source_id}/versions/{version_id}/chunks")
        return [Passage.model_validate(row) for row in result["items"]]

    def track_answer(
        self,
        *,
        external_answer_id: str,
        answer: str,
        sources: list[Reference],
        question: str | None = None,
        context_ref: str | None = None,
        user_ref: str | None = None,
        delivered_at: datetime | None = None,
        model_ref: str | None = None,
        prompt_ref: str | None = None,
        knowledge_scope: dict[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> Record:
        payload = {
            "external_answer_id": external_answer_id,
            "answer": answer,
            "sources": sources,
            "question": question,
            "context_ref": context_ref,
            "user_ref": user_ref,
            "delivered_at": (delivered_at or datetime.now(UTC)).isoformat(),
            "model_ref": model_ref,
            "prompt_ref": prompt_ref,
            "knowledge_scope": knowledge_scope or {},
        }
        return Record.model_validate(self._call("answers", payload, idempotency_key))

    def answer(self, answer_id: str) -> dict:
        return self._call(f"answers/{answer_id}")

    def claims(self, answer_id: str) -> list[dict]:
        return self._call(f"answers/{answer_id}/claims")["items"]

    def job(self, job_id: str) -> dict:
        return self._call(f"jobs/{job_id}")

    def impacts(
        self,
        *,
        change_event_id: str | None = None,
        job_id: str | None = None,
        source_id: str | None = None,
        answer_id: str | None = None,
        verdict: str | None = None,
        cursor: str | None = None,
        limit: int = 25,
    ) -> dict:
        params = {
            "change_event_id": change_event_id,
            "job_id": job_id,
            "source_id": source_id,
            "answer_id": answer_id,
            "verdict": verdict,
            "cursor": cursor,
            "limit": limit,
        }
        return self._call(
            "impacts?" + urlencode({k: v for k, v in params.items() if v is not None})
        )

    def impact(self, impact_id: str) -> dict:
        return self._call(f"impacts/{impact_id}")

    def reanalyze(
        self, change_event_id: str, *, idempotency_key: str | None = None
    ) -> dict:
        return self._call(
            "analysis/jobs", {"change_event_id": change_event_id}, idempotency_key
        )

    def withdraw_source(
        self,
        source_id: str,
        expected_previous_version_id: str,
        *,
        idempotency_key: str | None = None,
    ) -> Source:
        return Source.model_validate(
            self._call(
                f"sources/{source_id}/withdraw",
                {"expected_previous_version_id": expected_previous_version_id},
                idempotency_key,
            )
        )

    def wait(self, job_id: str, timeout: float = 60) -> dict:
        end = time.monotonic() + timeout
        while True:
            job = self.job(job_id)
            if job["state"] not in {"running", "queued"}:
                return job
            if time.monotonic() >= end:
                raise TimeoutError("Analysis is still pending")
            time.sleep(0.5)
