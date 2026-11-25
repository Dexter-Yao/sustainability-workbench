# ABOUTME(en): Runs a complete local SQLite unit of work off the event loop.
# ABOUTME(en): Each transaction owns its connection and enables foreign-key enforcement.
from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path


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
            autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL,
            isolation_level=None,
        )
        with closing(connection), connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            return operation(connection)
