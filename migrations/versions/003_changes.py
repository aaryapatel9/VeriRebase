from alembic import op
from sqlalchemy import literal, select

from migrations.schema_001 import jobs
from migrations.schema_003 import additions, events, metadata

revision = "003"
down_revision = "002"


def upgrade():
    db = op.get_bind()
    metadata.create_all(db, tables=additions)
    keys = [
        "id",
        "project_id",
        "source_id",
        "old_version_id",
        "new_version_id",
        "created_at",
    ]
    db.execute(
        events.insert().from_select(
            [*keys, "type", "status", "attempts", "backfill"],
            select(
                *(jobs.c[k] for k in keys),
                literal("revision"),
                literal("queued"),
                literal(0),
                literal(True),
            ),
        )
    )


def downgrade():
    metadata.drop_all(op.get_bind(), tables=additions)
