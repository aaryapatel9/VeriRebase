from alembic import op
from sqlalchemy import select

from migrations.schema_002 import additions, chunks, metadata
from packages.core.passages import split_version

revision = "002"
down_revision = "001"


def upgrade():
    db = op.get_bind()
    metadata.create_all(db, tables=additions)
    versions = metadata.tables["source_versions"]
    for row in db.execute(select(versions).execution_options(yield_per=20)).mappings():
        rows = list(split_version(row))
        if rows:
            db.execute(chunks.insert(), rows)


def downgrade():
    metadata.drop_all(op.get_bind(), tables=additions)
