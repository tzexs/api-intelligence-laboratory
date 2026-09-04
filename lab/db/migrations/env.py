"""Alembic, wired to the same engine resolution everything else uses.

There is deliberately no database URL in ``alembic.ini``. ``LAB_DATABASE_URL``
is where this application looks, and a second place to configure the same thing
is how a migration gets run against the wrong database.
"""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from lab.db.models import Base

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    """One database, named in one place — and three ways of handing it in.

    ``config.attributes`` is how :mod:`lab.db.migrate` passes it, which is what
    ``bench db upgrade`` runs; ``-x url=`` is the shell override; and
    ``LAB_DATABASE_URL`` is what every other command reads. Never the ini file.
    """
    url = config.attributes.get("url")
    url = url or context.get_x_argument(as_dictionary=True).get("url")
    url = url or os.environ.get("LAB_DATABASE_URL")
    if not url:
        raise RuntimeError(
            "no database configured. Set LAB_DATABASE_URL, pass one with "
            "`alembic -x url=... upgrade head`, or run `bench db upgrade`."
        )
    return url


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # SQLite cannot ALTER most things in place; batch mode rewrites the
        # table instead. Harmless on PostgreSQL, and it means one revision runs
        # on a laptop file and on the real thing.
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
