"""Copy all application data from local MySQL to Neon PostgreSQL.

MySQL is the source of truth. Running with --replace-neon replaces data in
the application tables on Neon; connection strings are never printed.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Iterable

from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.sql.schema import Table
from sqlalchemy.sql.sqltypes import Integer

from config import build_mysql_url, normalize_database_url
from models import db


def require_environment(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing {name} in .env.")
    return value


def local_mysql_url() -> str:
    return build_mysql_url(
        require_environment("MYSQL_HOST"),
        os.getenv("MYSQL_PORT", "3306"),
        os.getenv("MYSQL_USER", "root"),
        os.getenv("MYSQL_PASSWORD", ""),
        os.getenv("MYSQL_DATABASE", "qr_attendance"),
    )


def neon_database_url() -> str:
    url = normalize_database_url(require_environment("DATABASE_URL"))
    if not url.startswith("postgresql+"):
        raise RuntimeError("DATABASE_URL must be a PostgreSQL/Neon connection string.")
    return url


def application_tables() -> list[Table]:
    """Return application tables in foreign-key dependency order."""
    return list(db.metadata.sorted_tables)


def count_rows(connection: Connection, tables: Iterable[Table]) -> dict[str, int]:
    return {
        table.name: connection.execute(
            select(text("count(*)")).select_from(table)
        ).scalar_one()
        for table in tables
    }


def validate_source_schema(source_engine: Engine, table_names: set[str]) -> None:
    found = set(inspect(source_engine).get_table_names())
    missing = sorted(table_names - found)
    if missing:
        raise RuntimeError("Local MySQL is missing tables: " + ", ".join(missing))


def reset_postgres_sequences(connection: Connection, tables: Iterable[Table]) -> None:
    """Advance PostgreSQL sequences after inserting existing primary keys."""
    for table in tables:
        for column in table.primary_key.columns:
            if not isinstance(column.type, Integer):
                continue
            sequence = connection.execute(
                text("SELECT pg_get_serial_sequence(:table_name, :column_name)"),
                {"table_name": table.name, "column_name": column.name},
            ).scalar_one()
            if not sequence:
                continue
            maximum = connection.execute(
                select(text("max(" + column.name + ")")).select_from(table)
            ).scalar_one()
            if maximum is None:
                connection.execute(
                    text("SELECT setval(CAST(:sequence AS regclass), 1, false)"),
                    {"sequence": sequence},
                )
            else:
                connection.execute(
                    text("SELECT setval(CAST(:sequence AS regclass), :value, true)"),
                    {"sequence": sequence, "value": maximum},
                )


def sync_mysql_to_neon(replace_neon: bool) -> None:
    source_engine = create_engine(local_mysql_url())
    target_engine = create_engine(neon_database_url())
    tables = application_tables()
    table_names = {table.name for table in tables}

    try:
        validate_source_schema(source_engine, table_names)
        db.metadata.create_all(target_engine)

        with source_engine.connect() as source_connection:
            source_counts = count_rows(source_connection, tables)
            rows_by_table = {
                table.name: [
                    dict(row)
                    for row in source_connection.execute(select(table)).mappings()
                ]
                for table in tables
            }

        with target_engine.connect() as target_connection:
            target_counts = count_rows(target_connection, tables)

        print("Local MySQL:")
        for table in tables:
            print(f"- {table.name}: {source_counts[table.name]}")
        print("Current Neon:")
        for table in tables:
            print(f"- {table.name}: {target_counts[table.name]}")

        if not replace_neon:
            print("Dry run only. Add --replace-neon to perform the synchronization.")
            return

        with target_engine.begin() as target_connection:
            for table in reversed(tables):
                target_connection.execute(table.delete())
            for table in tables:
                rows = rows_by_table[table.name]
                if rows:
                    target_connection.execute(table.insert(), rows)
            reset_postgres_sequences(target_connection, tables)

        with target_engine.connect() as target_connection:
            synced_counts = count_rows(target_connection, tables)
        if synced_counts != source_counts:
            raise RuntimeError("Synchronization did not complete: record counts differ.")
        print("Synchronization completed: Neon now matches local MySQL.")
    finally:
        source_engine.dispose()
        target_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Synchronize all application data from local MySQL to Neon PostgreSQL."
    )
    parser.add_argument(
        "--replace-neon",
        action="store_true",
        help="Replace application data on Neon with the local MySQL data.",
    )
    arguments = parser.parse_args()
    load_dotenv(".env", override=True)
    sync_mysql_to_neon(arguments.replace_neon)
