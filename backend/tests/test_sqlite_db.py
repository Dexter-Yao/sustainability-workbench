# ABOUTME(en): Exercise file-backed SQLite transactions without the standalone service stack.
# ABOUTME(en): A minimal report-shaped fixture verifies compare-and-set and atomic event writes.
from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from sustainability_desk.persistence.sqlite_db import SQLiteDatabase


@pytest.fixture
async def report_db(tmp_path: Path) -> Path:
    path = tmp_path / "report #1.sqlite3"

    def initialize(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE TABLE report (id TEXT PRIMARY KEY, sequence INTEGER, body TEXT)"
        )
        connection.execute(
            "CREATE TABLE report_event (report_id TEXT REFERENCES report(id), body TEXT)"
        )
        connection.execute("INSERT INTO report VALUES ('draft', 0, 'initial')")

    await SQLiteDatabase(path).write(initialize)
    return path


def _saved_report(connection: sqlite3.Connection) -> tuple[int, str, list[str]]:
    row = connection.execute(
        "SELECT sequence, body FROM report WHERE id = 'draft'"
    ).fetchone()
    assert isinstance(row, sqlite3.Row)
    events = connection.execute(
        "SELECT body FROM report_event WHERE report_id = 'draft'"
    ).fetchall()
    return row["sequence"], row["body"], [event["body"] for event in events]


async def test_competing_saves_commit_only_the_current_revision(report_db: Path) -> None:
    async def save(body: str) -> bool:
        def write(connection: sqlite3.Connection) -> bool:
            change = connection.execute(
                "UPDATE report SET sequence = sequence + 1, body = ? "
                "WHERE id = 'draft' AND sequence = 0",
                (body,),
            )
            if change.rowcount == 0:
                return False
            connection.execute("INSERT INTO report_event VALUES ('draft', ?)", (body,))
            return True

        return await SQLiteDatabase(report_db).write(write)

    first, second = await asyncio.gather(save("first"), save("second"))
    assert first != second
    winner = "first" if first else "second"
    assert await SQLiteDatabase(report_db).read(_saved_report) == (1, winner, [winner])


async def test_foreign_key_failure_rolls_back_report_and_event(report_db: Path) -> None:
    def write(connection: sqlite3.Connection) -> None:
        connection.execute("UPDATE report SET sequence = 1, body = 'changed'")
        connection.execute("INSERT INTO report_event VALUES ('draft', 'changed')")
        connection.execute("INSERT INTO report_event VALUES ('missing', 'invalid')")

    database = SQLiteDatabase(report_db)
    with pytest.raises(sqlite3.IntegrityError) as error:
        await database.write(write)
    assert error.value.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY
    assert await database.read(_saved_report) == (0, "initial", [])


async def test_read_is_read_only_and_does_not_create_a_database(
    tmp_path: Path, report_db: Path
) -> None:
    with pytest.raises(sqlite3.OperationalError) as error:
        await SQLiteDatabase(report_db).read(
            lambda connection: connection.execute("DELETE FROM report")
        )
    assert error.value.sqlite_errorcode == sqlite3.SQLITE_READONLY
    assert await SQLiteDatabase(report_db).read(_saved_report) == (0, "initial", [])

    missing = tmp_path / "absent.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        await SQLiteDatabase(missing).read(_saved_report)
    assert not missing.exists()


async def test_write_acquires_the_writer_lock_before_running_its_callback(
    report_db: Path,
) -> None:
    def unexpected_write(connection: sqlite3.Connection) -> None:
        pytest.fail("The callback ran before this connection acquired the write lock")

    with closing(sqlite3.connect(report_db, isolation_level=None)) as writer:
        assert writer.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError) as error:
            await SQLiteDatabase(report_db, busy_timeout_seconds=0).write(unexpected_write)
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
