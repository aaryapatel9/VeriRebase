from alembic import context

from apps.api.db import engine
from migrations.schema_004 import metadata

with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
