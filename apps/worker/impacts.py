"""Bounded evidence selection, immutable evaluation snapshots and fenced publication."""

import os
import random
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select

from apps.api.db import uid
from apps.worker.outbox import notify
from migrations.schema_001 import sources, versions
from migrations.schema_002 import analysis, answers, chunks, claims, evidence, refs
from migrations.schema_003 import events, passages
from migrations.schema_004 import authority, impacts, runs, withdrawals
from packages.core.evidence import tokens
from packages.core.impact import VERSION, Policy, compare_claim, decide, utc
from packages.core.inference import load_models

BATCH = 100
MAX_CANDIDATES = 250
MAX_LINKED = 5000


def reserve(db, job_id):
    now = datetime.now(UTC)
    with db.begin() as conn:
        query = select(runs).where(
            runs.c.state.in_(["queued", "running"]),
            or_(runs.c.lease_until.is_(None), runs.c.lease_until <= now),
        )
        if job_id:
            query = query.where(runs.c.id == job_id)
        job = (
            conn.execute(
                query.order_by(runs.c.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            .mappings()
            .first()
        )
        if not job:
            return None
        new = dict(job)
        new.update(
            state="running",
            attempts=job["attempts"] + 1,
            lease_until=now + timedelta(minutes=10),
            refresh=False,
        )
        conn.execute(runs.update().where(runs.c.id == job["id"]).values(**new))
        return new


def reason(links, references, changed, old, withdrawn, metadata, verified):
    if withdrawn:
        return "source_deleted"
    if any(r["chunk_id"] is None for r in references):
        return "document_reference_only"
    if not verified or not links:
        return "incomplete_evidence"
    if any(link["version_id"] != old for link in links):
        return "earlier_revision"
    if metadata:
        return "applicability_changed"
    if any(link["chunk_id"] in changed for link in links):
        return "linked_chunk_changed"
    return None


def grouped(conn, table, field, ids, project):
    result = defaultdict(list)
    for start in range(0, len(ids), BATCH):
        query = select(table).where(
            table.c.project_id == project,
            table.c[field].in_(ids[start : start + BATCH]),
        )
        for row in conn.execute(query).mappings():
            result[row[field]].append(row)
    return result


def candidates(conn, job, event, new, withdrawn) -> tuple:
    project = job["project_id"]
    source = event["source_id"]
    old = event["old_version_id"]
    before = select(versions.c.id).where(
        versions.c.project_id == project,
        versions.c.source_id == source,
        versions.c.revision < new["revision"],
    )
    change_rows = (
        conn.execute(
            select(passages).filter_by(project_id=project, change_event_id=event["id"])
        )
        .mappings()
        .all()
    )
    changed = set()
    mapping = defaultdict(set)
    metadata = event["type"] == "metadata_only"
    for row in change_rows:
        key = row["old_chunk_id"]
        if key and row["new_chunk_id"]:
            mapping[key].add(row["new_chunk_id"])
        if key and (
            row["classification"] != "equivalent"
            or not row["new"]
            or row["old"]["text"] != row["new"]["text"]
        ):
            changed.add(key)
        if row["kind"] == "metadata_only" and "scope" in row["signals"]["metadata"]:
            metadata = True
    # The union starts from the two reverse indexes, never from a project-wide answer scan.
    referenced = select(refs.c.answer_id).where(
        refs.c.project_id == project, refs.c.version_id.in_(before)
    )
    direct = select(evidence.c.claim_id).where(
        evidence.c.project_id == project,
        evidence.c.version_id == old,
        evidence.c.chunk_id.in_(changed),
    )
    linked = (
        select(claims.c.id)
        .where(claims.c.project_id == project, claims.c.answer_id.in_(referenced))
        .union(direct)
        .subquery()
    )
    ids = conn.scalars(
        select(linked.c.id).order_by(linked.c.id).limit(MAX_LINKED + 1)
    ).all()
    gaps = conn.scalar(
        select(func.count())
        .select_from(analysis)
        .where(
            analysis.c.project_id == project,
            analysis.c.answer_id.in_(referenced),
            analysis.c.state.in_(["failed", "queued", "running"]),
        )
    )
    existing = set(
        conn.scalars(
            select(impacts.c.claim_id).filter_by(project_id=project, job_id=job["id"])
        )
    )
    selected: list[tuple] = []
    skipped = 0
    reasons: Counter[str] = Counter()
    for start in range(0, min(len(ids), MAX_LINKED), BATCH):
        batch = ids[start : start + BATCH]
        rows = (
            conn.execute(
                select(claims)
                .where(claims.c.id.in_(batch), claims.c.project_id == project)
                .order_by(claims.c.id)
            )
            .mappings()
            .all()
        )
        references = grouped(
            conn, refs, "answer_id", list({x["answer_id"] for x in rows}), project
        )
        support = grouped(conn, evidence, "claim_id", batch, project)
        for claim in rows:
            original = [
                x for x in support[claim["id"]] if x["relation"] == "verified_support"
            ]
            relevant = [
                r for r in references[claim["answer_id"]] if r["source_id"] == source
            ]
            links = [x for x in original if x["source_id"] == source]
            why = reason(
                links,
                relevant,
                changed,
                old,
                withdrawn,
                metadata,
                claim["evidence_status"] == "verified_support",
            )
            if not why:
                skipped += 1
                continue
            reasons[why] += 1
            if claim["id"] not in existing and len(selected) < MAX_CANDIDATES:
                selected.append((claim, why, original, relevant))
    count = sum(reasons.values())
    return (
        selected,
        mapping,
        {
            "linked": min(len(ids), MAX_LINKED),
            "candidates": count,
            "reasons": dict(reasons),
            "skipped": skipped,
            "previous_results": len(existing),
            "unresolved_answers": gaps,
            "truncated": len(ids) > MAX_LINKED or count > len(selected) + len(existing),
        },
    )


def snapshot(conn, project, version_id):
    version = (
        conn.execute(
            select(
                versions,
                sources.c.title,
                authority.c.rank,
                withdrawals.c.id.is_not(None).label("withdrawn"),
            )
            .join(sources, sources.c.id == versions.c.source_id)
            .outerjoin(authority, authority.c.source_id == sources.c.id)
            .outerjoin(withdrawals, withdrawals.c.version_id == versions.c.id)
            .where(
                versions.c.id == version_id,
                versions.c.project_id == project,
                sources.c.project_id == project,
            )
        )
        .mappings()
        .one()
    )
    parts = (
        conn.execute(
            select(chunks)
            .filter_by(project_id=project, version_id=version_id)
            .order_by(chunks.c.ordinal)
        )
        .mappings()
        .all()
    )
    if any(
        p["text"] != version["normalized_content"][p["start_offset"] : p["end_offset"]]
        for p in parts
    ):
        raise ValueError("Invalid quote")
    return version, parts


def iso(date):
    return utc(date).isoformat() if date else None


def describe(version):
    return {
        "source_id": version["source_id"],
        "version_id": version["id"],
        "title": version["title"],
        "revision": version["revision"],
        "rank": version["rank"],
        "effective_from": iso(version["effective_from"]),
        "intent": version["change_intent"],
        "scope": version["scope"],
        "withdrawn": version["withdrawn"],
    }


def evaluate(
    job,
    event,
    item,
    answer,
    documents,
    current,
    mapping,
    model,
    model_error,
    budget,
    now,
):
    claim, why, original, refs_for_source = item
    source = event["source_id"]
    new = documents[event["new_version_id"]][0]
    prior_links = [r for r in original if r["source_id"] == source]
    related = prior_links or refs_for_source
    old = documents[related[0]["version_id"]][0]
    limits = []
    if len({r["version_id"] for r in related}) != 1:
        limits.append("MULTIPLE_ORIGINAL_VERSIONS")
    if model_error:
        limits.append("MODEL_UNAVAILABLE")
    if not prior_links:
        limits.append("NO_ORIGINAL_SUPPORT")
    if any(r["chunk_id"] is None for r in refs_for_source) and not prior_links:
        limits.append("DOCUMENT_ONLY")
    previous = []
    for link in original:
        version = documents[link["version_id"]][0]
        if (
            version["normalized_content"][link["start_offset"] : link["end_offset"]]
            != link["quote"]
        ):
            limits.append("INVALID_ORIGINAL_QUOTE")
            continue
        previous.append(
            {
                **describe(version),
                **{
                    k: link[k]
                    for k in ("chunk_id", "quote", "start_offset", "end_offset")
                },
            }
        )
    observations = []
    scores = []
    ids = sorted({source} | {link["source_id"] for link in original})
    for sid in ids:
        version, parts = documents[current[sid]]
        target = sid == source
        description = {**describe(version), "changed": target}
        if not target and (
            any(
                answer["knowledge_scope"].get(k) != v
                for k, v in version["scope"].items()
            )
            or (version["effective_from"] and utc(version["effective_from"]) > now)
        ):
            limits.append("ALTERNATIVE_APPLICABILITY")
        linked = [r for r in original if r["source_id"] == sid]
        anchors = set()
        for link in linked:
            if link["version_id"] == version["id"]:
                anchors.add(link["chunk_id"])
            elif target and link["version_id"] == event["old_version_id"]:
                anchors.update(mapping.get(link["chunk_id"], ()))
        # A removed passage may be replaced elsewhere. Search only the referenced source.
        words = tokens(claim["text"])

        def score(part):
            other = tokens(part["text"])
            return len(words & other) / max(1, len(words | other))

        matches = (
            []
            if version["withdrawn"]
            else [
                part for part in parts if part["id"] in anchors or score(part) >= 0.25
            ]
        )
        matches.sort(key=lambda x: (x["id"] not in anchors, -score(x)))
        if len(matches) > 5:
            limits.append("PASSAGE_BUDGET")
        if not matches:
            observations.append({**description, "relation": "removed"})
        for part in matches[:5]:
            if budget[0] <= 0:
                limits.append("PAIR_BUDGET")
                break
            budget[0] -= 1
            relation, detail = compare_claim(claim["text"], part["text"], model)
            observations.append(
                {
                    **description,
                    "chunk_id": part["id"],
                    "quote": part["text"],
                    "start_offset": part["start_offset"],
                    "end_offset": part["end_offset"],
                    "relation": relation,
                }
            )
            scores.append({"chunk_id": part["id"], **detail})
    policy = Policy(
        utc(answer["delivered_at"]),
        answer["question"],
        answer["knowledge_scope"],
        claim["kind"] == "factual" and claim["evidence_status"] == "verified_support",
        utc(new["effective_from"]) if new["effective_from"] else None,
        new["change_intent"],
        old["scope"],
        new["scope"],
        now,
        utc(old["effective_from"]) if old["effective_from"] else None,
    )
    verdict, rationale = decide(policy, observations, limits)
    return {
        "id": uid(),
        "job_id": job["id"],
        "project_id": job["project_id"],
        "change_event_id": event["id"],
        "claim_id": claim["id"],
        "algorithm_version": f"{VERSION}.{job['revision']}",
        "verdict": verdict,
        "rationale": rationale,
        "candidate_reason": why,
        "model_ref": model.verifier if model else "rules-only",
        "scores_json": scores,
        "evidence_json": {"original": previous, "current": observations},
        "evaluation_snapshot": {
            "evaluated_at": iso(now),
            "delivered_at": iso(answer["delivered_at"]),
            "knowledge_scope": answer["knowledge_scope"],
            "original": describe(old),
            "target": describe(new),
            "version_ids": [current[sid] for sid in ids],
            "limitations": sorted(set(limits)),
        },
    }


def analyze(db, job, model=None):
    project = job["project_id"]
    now = datetime.now(UTC)
    with db.connect() as conn:
        event = (
            conn.execute(
                select(events).filter_by(id=job["change_event_id"], project_id=project)
            )
            .mappings()
            .one()
        )
        target, parts = snapshot(conn, project, event["new_version_id"])
        selected, mapping, summary = candidates(
            conn, job, event, target, target["withdrawn"]
        )
        records = grouped(
            conn,
            answers,
            "id",
            list({c["answer_id"] for c, _, _, _ in selected}),
            project,
        )
        ids = {link["source_id"] for _, _, links, _ in selected for link in links}
        current = {
            s.id: s.current_version_id
            for s in conn.execute(
                select(sources.c.id, sources.c.current_version_id).where(
                    sources.c.project_id == project, sources.c.id.in_(ids)
                )
            )
        }
        current[event["source_id"]] = event["new_version_id"]
        originals = {
            r["version_id"]
            for _, _, links, references in selected
            for r in [*links, *references]
        }
        documents = {target["id"]: (target, parts)}
        for identifier in (originals | set(current.values())) - documents.keys():
            documents[identifier] = snapshot(conn, project, identifier)
    unavailable = False
    if selected and not model and os.getenv("VR_MODELS"):
        try:
            model = load_models(os.environ["VR_MODELS"])
        except Exception:  # noqa: BLE001 - stay conservative on missing inference artifacts
            unavailable = True
    budget = [300]
    rows = [
        evaluate(
            job,
            event,
            item,
            records[item[0]["answer_id"]][0],
            documents,
            current,
            mapping,
            model,
            unavailable,
            budget,
            now,
        )
        for item in selected
    ]
    summary["pairs"] = 300 - budget[0]
    return rows, summary


def finish(db, job, rows, summary, retry=False):
    with db.begin() as conn:
        query = (
            select(runs)
            .where(
                runs.c.id == job["id"],
                runs.c.project_id == job["project_id"],
                runs.c.state == "running",
                runs.c.attempts == job["attempts"],
                runs.c.lease_until == job["lease_until"],
            )
            .with_for_update()
        )
        active = conn.execute(query).mappings().first()
        if not active:
            return
        if rows:
            conn.execute(impacts.insert(), rows)
        delay = None
        attempts = job["attempts"]
        if retry or active["refresh"]:
            state = "queued"
            if retry:
                delay = datetime.now(UTC) + timedelta(
                    seconds=2**attempts + random.random()
                )
            else:
                attempts = 0
            notify(conn, job["project_id"], "impact", job["id"])
        elif "error_code" in summary:
            state = "failed"
        else:
            counts = dict(
                conn.execute(
                    select(impacts.c.verdict, func.count())
                    .filter_by(job_id=job["id"])
                    .group_by(impacts.c.verdict)
                ).all()
            )
            attempted = sum(counts.values())
            completed = attempted - counts.get("needs_review", 0)
            summary.update(verdicts=counts, attempted=attempted, completed=completed)
            state = (
                "partial"
                if completed != attempted
                or summary["truncated"]
                or summary["unresolved_answers"]
                else "completed"
            )
        conn.execute(
            runs.update()
            .where(runs.c.id == job["id"])
            .values(
                state=state,
                result=summary,
                lease_until=delay,
                attempts=attempts,
                refresh=False,
            )
        )


def process_impact(db, *, job_id=None, model=None):
    job = reserve(db, job_id)
    if not job:
        return False
    if job["attempts"] > 3:
        finish(db, job, [], {"error_code": "LEASE_EXHAUSTED"})
        return True
    try:
        rows, summary = analyze(db, job, model)
    except ValueError:
        finish(db, job, [], {"error_code": "INVALID_EVIDENCE"})
    except Exception:  # noqa: BLE001 - do not persist raw model/SQL errors
        finish(db, job, [], {"error_code": "IMPACT_FAILED"}, job["attempts"] < 3)
    else:
        finish(db, job, rows, summary)
    return True
