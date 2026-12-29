"""Run the migrations; see onboarding/database.py and alembic.ini."""

from alembic import context
from onboarding.database import Base, open_engine

database_url: str | None = context.config.get_main_option("sqlalchemy.url")
if database_url is None:
    raise RuntimeError("no database URL to migrate")

engine = open_engine(database_url)
with engine.connect() as connection:
    # SQLite cannot alter most columns in place; batch mode copies the table.
    context.configure(
        connection=connection, target_metadata=Base.metadata, render_as_batch=True
    )
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
