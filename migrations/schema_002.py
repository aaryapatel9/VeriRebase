"""Snapshot of M2 additions, separate from the frozen M1 metadata."""

import sqlalchemy as sa

from migrations.schema_001 import col, created, data, fk, project, uid, unique
from migrations.schema_001 import metadata as baseline

metadata = sa.MetaData()
for existing in baseline.sorted_tables:
    existing.to_metadata(metadata)


def table(name, *args):
    return sa.Table(
        name,
        metadata,
        sa.Column("id", uid, primary_key=True),
        project(),
        unique("project_id", "id"),
        *args,
    )


def link(table_name, field):
    return fk(["project_id", field], [table_name + ".project_id", table_name + ".id"])


def version_link():
    return fk(
        ["project_id", "source_id", "version_id"],
        [
            "source_versions.project_id",
            "source_versions.source_id",
            "source_versions.id",
        ],
    )


def chunk_link():
    return fk(
        ["project_id", "version_id", "chunk_id"],
        ["source_chunks.project_id", "source_chunks.version_id", "source_chunks.id"],
    )


def spans():
    return [
        col("start_offset", sa.Integer),
        col("end_offset", sa.Integer),
        sa.CheckConstraint("start_offset>=0 AND end_offset>start_offset"),
    ]


chunks = table(
    "source_chunks",
    col("source_id", uid),
    col("version_id", uid),
    col("ordinal", sa.Integer),
    *spans(),
    col("text"),
    col("fingerprint"),
    version_link(),
    unique("version_id", "ordinal"),
    unique("project_id", "version_id", "id"),
)
answers = table(
    "answers",
    col("external_answer_id"),
    col("fingerprint"),
    sa.Column("user_ref", sa.Text),
    sa.Column("question", sa.Text),
    sa.Column("context_ref", sa.Text),
    col("answer"),
    col("delivered_at", sa.DateTime(timezone=True)),
    sa.Column("model_ref", sa.Text),
    sa.Column("prompt_ref", sa.Text),
    col("knowledge_scope", data),
    col("status"),
    created(),
    unique("project_id", "external_answer_id"),
)
sa.Index("ix_delivered", answers.c.project_id, answers.c.delivered_at)
refs = table(
    "answer_sources",
    col("answer_id", uid),
    col("source_id", uid),
    col("version_id", uid),
    sa.Column("chunk_id", uid),
    col("kind"),
    link("answers", "answer_id"),
    version_link(),
    chunk_link(),
)
analysis = table(
    "answer_jobs",
    col("answer_id", uid),
    col("state"),
    sa.Column("result", data),
    col("attempts", sa.Integer),
    sa.Column("lease_until", sa.DateTime(timezone=True)),
    created(),
    unique("answer_id"),
    link("answers", "answer_id"),
)
sa.Index("ix_answer_queue", analysis.c.state, analysis.c.lease_until)
claims = table(
    "claims",
    col("answer_id", uid),
    col("text"),
    *spans(),
    col("occurrences", data),
    col("kind"),
    col("temporal_scope"),
    col("extraction_status"),
    col("evidence_status"),
    link("answers", "answer_id"),
)
evidence = table(
    "claim_evidence",
    col("claim_id", uid),
    col("source_id", uid),
    col("version_id", uid),
    col("chunk_id", uid),
    col("quote"),
    *spans(),
    col("relation"),
    col("scores", data),
    col("verifier_version"),
    version_link(),
    chunk_link(),
    link("claims", "claim_id"),
    unique("claim_id", "chunk_id"),
)
for target in (refs, evidence):
    for field in ("version_id", "chunk_id"):
        sa.Index(
            "ix_" + target.name + "_" + field, target.c.project_id, target.c[field]
        )
for target in (refs, claims):
    sa.Index("ix_" + target.name + "_answer", target.c.answer_id)
additions = [t for t in metadata.sorted_tables if t.name not in baseline.tables]
