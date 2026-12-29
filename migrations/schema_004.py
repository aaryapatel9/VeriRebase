"""Impact analysis and durable job notifications."""

import sqlalchemy as sa

from migrations.schema_001 import col, created, data, fk, project, uid, unique
from migrations.schema_003 import metadata as prior

metadata = sa.MetaData()
for base in prior.sorted_tables:
    base.to_metadata(metadata)


def link(table, key):
    return fk(["project_id", key], [table + ".project_id", table + ".id"])


def table(name, *args):
    return sa.Table(
        name,
        metadata,
        sa.Column("id", uid, primary_key=True),
        project(),
        unique("project_id", "id"),
        *args,
    )


instant = sa.DateTime(timezone=True)
authority = table(
    "source_authority",
    col("source_id", uid),
    col("rank", sa.Integer),
    unique("source_id"),
    link("sources", "source_id"),
)
withdrawals = table(
    "withdrawals",
    col("source_id", uid),
    col("version_id", uid),
    unique("version_id"),
    fk(
        ["project_id", "source_id", "version_id"],
        [
            "source_versions.project_id",
            "source_versions.source_id",
            "source_versions.id",
        ],
    ),
)
outbox = table(
    "outbox_events",
    col("event_type"),
    col("resource_id", uid),
    col("attempts", sa.Integer),
    created(),
    sa.Column("published_at", instant),
    sa.Column("retry_at", instant),
)
sa.Index("ix_outbox_pending", outbox.c.published_at, outbox.c.retry_at)
runs = table(
    "impact_jobs",
    col("change_event_id", uid),
    col("revision", sa.Integer),
    col("state"),
    col("attempts", sa.Integer),
    sa.Column("lease_until", instant),
    col("refresh", sa.Boolean),
    sa.Column("result", data),
    created(),
    link("change_events", "change_event_id"),
    unique("change_event_id", "revision"),
)
sa.Index("ix_impact_queue", runs.c.state, runs.c.lease_until)
impacts = table(
    "impact_results",
    col("job_id", uid),
    col("change_event_id", uid),
    col("claim_id", uid),
    col("verdict"),
    col("rationale"),
    col("candidate_reason"),
    col("evaluation_snapshot", data),
    col("evidence_json", data),
    col("scores_json", data),
    col("model_ref"),
    col("algorithm_version"),
    created(),
    link("impact_jobs", "job_id"),
    link("change_events", "change_event_id"),
    link("claims", "claim_id"),
    unique("change_event_id", "claim_id", "algorithm_version"),
)
sa.Index("ix_verdict", impacts.c.project_id, impacts.c.verdict)
sa.Index("ix_impact_job", impacts.c.job_id)
additions = [authority, withdrawals, outbox, runs, impacts]
