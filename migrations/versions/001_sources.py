from alembic import op

from migrations.schema_001 import metadata

revision = "001"
down_revision = None


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    metadata.create_all(op.get_bind())


def downgrade():
    metadata.drop_all(op.get_bind())
