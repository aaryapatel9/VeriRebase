from uuid import uuid4

from alembic import op
from sqlalchemy import select

from migrations.schema_003 import events
from migrations.schema_004 import additions, metadata, outbox, runs

revision = "004"
down_revision = "003"


def upgrade():
    db = op.get_bind()
    metadata.create_all(db, tables=additions)
    query = select(events.c.id, events.c.project_id).where(
        events.c.status == "completed"
    )
    for row in db.execute(query.execution_options(yield_per=100)):
        job = str(uuid4())
        db.execute(
            runs.insert().values(
                id=job,
                project_id=row.project_id,
                change_event_id=row.id,
                revision=1,
                state="queued",
                attempts=0,
                refresh=False,
            )
        )
        db.execute(
            outbox.insert().values(
                id=str(uuid4()),
                project_id=row.project_id,
                event_type="impact",
                resource_id=job,
                attempts=0,
            )
        )


def downgrade():
    metadata.drop_all(op.get_bind(), tables=additions)
