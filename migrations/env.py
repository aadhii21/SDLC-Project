from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from config.settings import settings
from sdlc_platform.db import models  # noqa: F401 -- registers tables on Base.metadata
from sdlc_platform.db.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)
config.set_main_option("sqlalchemy.url", config.get_main_option("sqlalchemy.url") or settings.database_url)
target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    """Only manage tables declared in our models. LangGraph's checkpoint
    tables share this database but are owned by langgraph-checkpoint-postgres;
    autogenerate must never propose dropping them."""
    if type_ == "table" and reflected and compare_to is None:
        return False
    if type_ == "index" and reflected and compare_to is None and getattr(obj, "table", None) is not None \
            and obj.table.name not in target_metadata.tables:
        return False
    return True


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata,
                      literal_binds=True, dialect_opts={"paramstyle": "named"}, compare_type=True,
                      include_object=include_object)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.",
                                     poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True,
                          include_object=include_object)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
