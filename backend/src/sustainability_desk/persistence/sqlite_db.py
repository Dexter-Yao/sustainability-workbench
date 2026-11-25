# ABOUTME(en): Runs a complete local SQLite unit of work off the event loop.
# ABOUTME(en): Each transaction owns its connection and enables foreign-key enforcement.
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4


def utc_timestamp(value: datetime) -> str:
    """Encode a UTC instant in the ordered representation shared by all tables."""
    if value.tzinfo is None:
        raise ValueError("SQLite timestamps require a timezone")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


sqlite3.register_converter("UUID_TEXT", lambda raw: UUID(raw.decode()))
sqlite3.register_converter("UTC_TEXT", lambda raw: datetime.fromisoformat(raw.decode()))
sqlite3.register_converter("JSON_TEXT", json.loads)


def _value(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return utc_timestamp(value)
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, default=_value)
    return value


def execute(connection: sqlite3.Connection, sql: str, *parameters: object) -> sqlite3.Cursor:
    """Bind domain inputs to a parameterized SQLite statement."""
    return connection.execute(sql, tuple(_value(value) for value in parameters))


def execute_many(
    connection: sqlite3.Connection, sql: str, parameters: Iterable[Iterable[object]]
) -> None:
    """Bind parameter rows to one SQLite write statement."""
    connection.executemany(sql, (tuple(_value(value) for value in row) for row in parameters))


def fetch_one(connection: sqlite3.Connection, sql: str, *parameters: object) -> sqlite3.Row | None:
    """Read one typed row from a parameterized SQLite statement."""
    return execute(connection, sql, *parameters).fetchone()


def fetch_all(connection: sqlite3.Connection, sql: str, *parameters: object) -> list[sqlite3.Row]:
    """Materialize typed rows before closing a transaction."""
    return execute(connection, sql, *parameters).fetchall()


def fetch_value(connection: sqlite3.Connection, sql: str, *parameters: object) -> object:
    """Read the first scalar or None when the statement returned no row."""
    row = fetch_one(connection, sql, *parameters)
    return row[0] if row is not None else None


class SQLiteDatabase:
    """Open short transactions against one local database file."""

    def __init__(self, path: Path, *, busy_timeout_seconds: float = 5.0) -> None:
        """Bind this database to a caller-owned file and bound lock waits."""
        self._uri = path.absolute().as_uri()
        self._busy_timeout_seconds = busy_timeout_seconds

    async def read[Result](self, operation: Callable[[sqlite3.Connection], Result]) -> Result:
        """Read a snapshot without creating or modifying the file."""
        return await asyncio.to_thread(self._transaction, operation, write=False)

    async def write[Result](self, operation: Callable[[sqlite3.Connection], Result]) -> Result:
        """Run a short write with a reserved writer lock and commit or roll back as a unit."""
        return await asyncio.to_thread(self._transaction, operation, write=True)

    def _transaction[Result](
        self, operation: Callable[[sqlite3.Connection], Result], *, write: bool
    ) -> Result:
        mode = "rwc" if write else "ro"
        connection = sqlite3.connect(
            f"{self._uri}?mode={mode}",
            uri=True,
            timeout=self._busy_timeout_seconds,
            detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
            autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL,
            isolation_level=None,
        )
        with closing(connection), connection:
            connection.row_factory = sqlite3.Row
            connection.create_function("utc_now", 0, lambda: utc_timestamp(datetime.now(UTC)))
            connection.create_function("new_uuid", 0, lambda: str(uuid4()))
            connection.create_function("regexp", 2, lambda pattern, value: bool(re.search(pattern, value)), deterministic=True)
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            return operation(connection)
