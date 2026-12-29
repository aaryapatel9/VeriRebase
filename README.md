# VeriRebase

VeriRebase records delivered AI answers, extracts claims and links them to passages from the exact source revisions used during generation. Inspect historical quotes, coverage and source edits in a local dashboard.

**Experimental · M4.** [Inspect the impact of a change](docs/impacts.md) on past claims, including temporal verdicts, competing evidence and coverage gaps. [Compare source revisions](docs/changes.md) or [run the SDK example](docs/answers.md). Correction review and webhook delivery remain on the roadmap.

## Try it locally

Install Docker with Compose and Python 3.11 or later. On Windows use Docker Desktop in Linux container mode. The default stack requires no weights or provider credentials. Claim extraction falls back to unverified candidates until you configure an extractor. From the repository root run

```sh
python setup_local.py
docker compose up --build -d --wait
python demo.py
```

Run setup once. It generates random credentials in the ignored `.env` file and refuses to overwrite it. Open [the dashboard](http://127.0.0.1:3000), enter the value of `LOCAL_KEY` from that file and select **Refund policy**. Expand v1 to compare the original 30 days with the revised 15 days. Use **New revision** to submit another change and watch the comparison complete. The demo can be repeated to verify persistence.

[API reference](http://127.0.0.1:8000/docs) · [Readiness](http://127.0.0.1:8000/v1/health/ready)

Stop with `docker compose down`. The PostgreSQL volume persists. Keep the original credentials for subsequent runs. Use `docker compose up -d --wait` to resume.

## Integration

Send `Authorization: Bearer <project key>` on data requests. Issue a key for another project with `docker compose exec api python -m apps.api.db my-project`. Append `--read-only` for a reader. Store the printed token securely.

| Request | Result |
| --- | --- |
| POST /v1/sources | Register a unique external_id, title, content and optional metadata |
| GET /v1/sources | Project documents and their current revision numbers |
| POST /v1/sources/{id}/versions | Submit content and expected_previous_version_id with a complete metadata snapshot |
| GET /v1/sources/{id}/versions | Newest first, including raw and normalized text |
| GET /v1/sources/{id}/changes | Saved revision pairs, exact passage excerpts, signals and rationales |
| GET /v1/sources/{id}/versions/{version_id}/chunks | Version-specific passages and Unicode offsets |
| POST /v1/answers | Record a delivery and queue claim extraction |
| GET /v1/answers | Search and filter recorded answers |
| GET /v1/answers/{id} | Exact response, references and tracking status |
| GET /v1/answers/{id}/claims | Claim occurrences, evidence and verification scores |
| POST /v1/sources/{id}/withdraw | Record withdrawal while preserving revision history |
| GET /v1/impacts | Filter by job, change event, answer, source or verdict |
| GET /v1/impacts/{id} | Inspect rationale, evidence snapshot and scores |
| POST /v1/analysis/jobs | Reanalyze a completed change_event_id |
| GET /v1/jobs/{id} | Poll comparison, extraction or impact analysis and check coverage |

List endpoints accept `limit` and the prior response's `next_cursor` as `cursor`. Choose a fresh `Idempotency-Key` for each logical write and reuse it on retries. A stale version or changed payload under the same key returns 409. See [demo.py](demo.py) for a complete request sequence.

## Design

FastAPI authenticates each request against a hashed, project-scoped key. The PostgreSQL transaction locks the project while checking the request fingerprint, inserting a revision and recording its comparison job. This intentionally serializes writes per project. Alembic runs at API startup.

Celery Beat periodically sends a wake-up through Redis. A worker leases a revision pair or delivered answer, performs inference outside the transaction, then publishes the results atomically. A lost wake-up is recovered on the next tick. Run a single scheduler.

Source text is normalized to Unicode NFC with LF line endings. Passage alignment uses fingerprints, section context, lexical matching and optional local inference. The [seed evaluation](benchmarks/README.md) compares three methods on 31 examples, including four historical edits from this repository.

## Roadmap

1. **M0–M1** Local stack, project keys, source revisions, worker and source dashboard.
2. **M2** Python SDK, delivered answers, exact claim spans and evidence links.
3. **M3** Passage alignment, semantic change detection and seed evaluation.
4. **M4** Reverse lookup, temporal applicability and claim revalidation.
5. **M5–M6** Verified correction drafts, reviewer sessions, signed delivery and end-to-end dashboard.
6. **M7** Held-out evaluation, security review and release validation.

See [contributing](CONTRIBUTING.md) and [security](SECURITY.md). Licensing is pending owner review.
