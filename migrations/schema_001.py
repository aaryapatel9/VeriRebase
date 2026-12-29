"""Frozen DDL for the first migration."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

metadata = sa.MetaData()
uid = sa.Uuid(as_uuid=False)
data = sa.JSON().with_variant(JSONB, "postgresql")


def col(name, typ=sa.Text):
    return sa.Column(name, typ, nullable=False)


def table(name, *args):
    return sa.Table(name, metadata, sa.Column("id", uid, primary_key=True), *args)


def project():
    return sa.Column(
        "project_id", uid, sa.ForeignKey("projects.id"), nullable=False, index=True
    )


def created():
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )


unique = sa.UniqueConstraint
fk = sa.ForeignKeyConstraint
projects = table(
    "projects",
    sa.Column("slug", sa.Text, unique=True, nullable=False),
    col("name"),
    created(),
)
keys = table(
    "api_keys",
    project(),
    col("prefix"),
    col("secret_hash"),
    col("scopes"),
    sa.Column("revoked_at", sa.DateTime(timezone=True)),
    unique("secret_hash"),
    created(),
)
sources = table(
    "sources",
    project(),
    col("external_id"),
    col("title"),
    col("current_version_id", uid),
    created(),
    unique("project_id", "external_id"),
    unique("project_id", "id"),
)
versions = table(
    "source_versions",
    project(),
    col("source_id", uid),
    col("revision", sa.Integer),
    col("raw_content"),
    col("normalized_content"),
    col("content_hash"),
    col("content_type"),
    col("scope", data),
    col("change_intent"),
    sa.Column("effective_from", sa.DateTime(timezone=True)),
    created(),
    unique("source_id", "revision"),
    unique("project_id", "source_id", "id"),
    fk(["project_id", "source_id"], ["sources.project_id", "sources.id"]),
)
sa.Index("ix_version_hash", versions.c.source_id, versions.c.content_hash)
jobs = table(
    "jobs",
    project(),
    col("source_id", uid),
    col("old_version_id", uid),
    col("new_version_id", uid),
    col("state"),
    sa.Column("result", data),
    created(),
    unique("new_version_id"),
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
sa.Index("ix_pending", jobs.c.state, jobs.c.created_at)
requests = table(
    "idempotency",
    project(),
    col("route"),
    col("key"),
    col("fingerprint"),
    col("response", data),
    unique("project_id", "route", "key"),
    created(),
)
