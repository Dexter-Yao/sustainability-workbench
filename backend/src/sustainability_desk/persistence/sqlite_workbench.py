# ABOUTME(en): Owns schema initialization order for the standalone SQLite workbench.
# ABOUTME(en): Never initializes an unrelated or unsupported database over existing data.
from __future__ import annotations

import sqlite3
from pathlib import Path

from sustainability_desk.accounts.service import AccountContext
from sustainability_desk.persistence.sqlite_accounts import ensure_local_owner, initialize_accounts
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase
from sustainability_desk.persistence.lightweight_report_generations import initialize_report_generations
from sustainability_desk.persistence.reports import initialize_reports
from sustainability_desk.persistence.sqlite_worker_queue import create_worker_queue_schema

_APPLICATION_ID = 0x53555354
_SCHEMA_VERSION = 2
_MINIMUM_SQLITE_VERSION = (3, 38, 0)


class SQLiteWorkbenchError(RuntimeError):
    """The requested database cannot be opened as a local workbench."""


async def open_sqlite_workbench(path: Path) -> tuple[SQLiteDatabase, AccountContext]:
    """Open one workbench file in a caller-owned directory and provision its local account."""
    if sqlite3.sqlite_version_info < _MINIMUM_SQLITE_VERSION:
        raise SQLiteWorkbenchError("The local workbench requires SQLite 3.38 or later")
    database = SQLiteDatabase(path)
    await database.write(_initialize_schema)
    return database, await ensure_local_owner(database)


def _initialize_schema(connection: sqlite3.Connection) -> None:
    application_id = connection.execute("PRAGMA application_id").fetchone()[0]
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if (application_id, version) == (_APPLICATION_ID, _SCHEMA_VERSION):
        return
    if application_id or version or connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
        raise SQLiteWorkbenchError("This file is not a supported workbench database")

    initialize_accounts(connection)
    initialize_reports(connection)
    create_worker_queue_schema(connection)
    _initialize_domain_tables(connection)
    initialize_report_generations(connection)
    connection.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
    connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")


def _initialize_domain_tables(connection: sqlite3.Connection) -> None:
    # executescript commits an open transaction. Install these statements in the same
    # transaction as the application marker and the parent tables.
    pending = ""
    for line in Path(__file__).with_name("workbench_schema.sql").read_text(encoding="utf-8").splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            connection.execute(pending)
            pending = ""
    if pending.strip():
        raise SQLiteWorkbenchError("The workbench schema contains an incomplete statement")
