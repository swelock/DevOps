"""One-shot schema upgrade; runtime role has no DDL privileges."""

import os
from pathlib import Path

import psycopg
from psycopg import sql

from campus.migrations import migrate

config = {
    "DATABASE_ENGINE": "postgresql",
    "DATABASE_HOST": os.environ["DATABASE_HOST"],
    "DATABASE_PORT": os.environ.get("DATABASE_PORT", "5432"),
    "DATABASE_NAME": os.environ["DATABASE_NAME"],
    "DATABASE_USER": os.environ["DATABASE_USER"],
    "DATABASE_PASSWORD": os.environ["DATABASE_PASSWORD"],
}
with psycopg.connect(
    host=config["DATABASE_HOST"],
    port=config["DATABASE_PORT"],
    dbname=config["DATABASE_NAME"],
    user=config["DATABASE_USER"],
    password=config["DATABASE_PASSWORD"],
) as connection:
    exists = connection.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s", ("campus_app",)
    ).fetchone()
    if not exists:
        connection.execute("CREATE ROLE campus_app LOGIN")
    connection.execute(
        sql.SQL("ALTER ROLE campus_app PASSWORD {}").format(
            sql.Literal(os.environ["APP_DATABASE_PASSWORD"])
        )
    )
    connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")

migrate(config)
with psycopg.connect(
    host=config["DATABASE_HOST"],
    port=config["DATABASE_PORT"],
    dbname=config["DATABASE_NAME"],
    user=config["DATABASE_USER"],
    password=config["DATABASE_PASSWORD"],
) as connection:
    connection.execute("GRANT USAGE ON SCHEMA public TO campus_app")
    connection.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON buildings, departments, rooms, users TO campus_app"
    )
    connection.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO campus_app")
print("Migrations applied; runtime role has DML privileges only.")
# Private container tmpfs; this marker holds no secrets and grants no privileges.
Path("/tmp/migrated").touch()  # nosec B108
