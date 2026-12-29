"""Immutable source-pair events. Each event uses its job UUID."""

import sqlalchemy as sa

from migrations.schema_001 import col, created, data, fk, project, uid, unique
from migrations.schema_002 import metadata as baseline

metadata = sa.MetaData()
for table in baseline.sorted_tables:
    table.to_metadata(metadata)

events = sa.Table(
    "change_events",
    metadata,
    sa.Column("id", uid, sa.ForeignKey("jobs.id"), primary_key=True),
    project(),
    col("source_id", uid),
    col("old_version_id", uid),
    col("new_version_id", uid),
    col("type"),
    col("status"),
    created(),
    col("attempts", sa.Integer),
    sa.Column("lease_until", sa.DateTime(timezone=True)),
    col("backfill", sa.Boolean),
    sa.Column("summary", data),
    unique("source_id", "old_version_id", "new_version_id"),
    unique("project_id", "id"),
    *[
        fk(
            ["project_id", "source_id", side + "_version_id"],
            [
                "source_versions.project_id",
                "source_versions.source_id",
                "source_versions.id",
            ],
        )
        for side in ("old", "new")
    ],
)
sa.Index("ix_changes_queue", events.c.status, events.c.lease_until)
passages = sa.Table(
    "passage_changes",
    metadata,
    sa.Column("id", uid, primary_key=True),
    project(),
    col("change_event_id", uid),
    col("ordinal", sa.Integer),
    sa.Column("old_chunk_id", uid),
    sa.Column("new_chunk_id", uid),
    col("kind"),
    col("classification"),
    sa.Column("alignment_score", sa.Float),
    col("rationale"),
    col("signals", data),
    sa.Column("old", data),
    sa.Column("new", data),
    unique("change_event_id", "ordinal"),
    fk(
        ["project_id", "change_event_id"],
        ["change_events.project_id", "change_events.id"],
    ),
    *[
        fk(
            ["project_id", side + "_chunk_id"],
            ["source_chunks.project_id", "source_chunks.id"],
        )
        for side in ("old", "new")
    ],
)
for name in ("old_chunk_id", "new_chunk_id"):
    sa.Index("ix_changes_" + name, passages.c.project_id, passages.c[name])
additions = [events, passages]
