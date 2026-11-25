# ABOUTME(en): Owns schema initialization order for the standalone SQLite workbench.
# ABOUTME(en): Never initializes an unrelated or unsupported database over existing data.
from __future__ import annotations

import sqlite3
from pathlib import Path

from sustainability_desk.accounts.service import AccountContext
from sustainability_desk.persistence.sqlite_accounts import ensure_local_owner, initialize_accounts
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase
from sustainability_desk.persistence.sqlite_report_generations import initialize_report_generations
from sustainability_desk.persistence.sqlite_reports import initialize_reports
from sustainability_desk.persistence.sqlite_worker_queue import create_worker_queue_schema

_APPLICATION_ID = 0x53555354
_SCHEMA_VERSION = 1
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
    initialize_report_generations(connection)
    connection.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
    connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
