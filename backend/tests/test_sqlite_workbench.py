# ABOUTME(en): Verifies the standalone store through its shared file-backed bootstrap.
from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from knowledge_package_fixtures import SSE_PACKAGE, SSE_REPORT_PROFILE_ID
from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.contract.new_report_state import new_report_state
from sustainability_desk.persistence import reports as sqlite_reports, sqlite_workbench


async def test_concurrent_open_provisions_one_account_and_keeps_owned_reports(tmp_path: Path) -> None:
    path = tmp_path / "workbench.sqlite3"
    (database, owner), (_, other) = await asyncio.gather(
        sqlite_workbench.open_sqlite_workbench(path),
        sqlite_workbench.open_sqlite_workbench(path),
    )
    assert owner.account_id == other.account_id
    report = await sqlite_reports.create_report(
        database,
        owner.account_id,
        title="合成报告",
        report_profile_id=SSE_REPORT_PROFILE_ID,
        contract_version=contract_version(SSE_PACKAGE),
        initial_state=new_report_state(SSE_PACKAGE, today=date(2026, 11, 25)),
    )

    reopened, account = await sqlite_workbench.open_sqlite_workbench(path)
    assert account.account_id == owner.account_id
    assert (await sqlite_reports.get_state(reopened, account.account_id, report.id)).state_seq == 1


@pytest.mark.parametrize(
    ("application_id", "user_version"),
    [(0, 0), (0x53555354, 1), (0x53555354, 2), (0x53555354, 3)],
    ids=["foreign", "partial", "prior", "previous_workbench"],
)
async def test_open_leaves_unsupported_database_intact(tmp_path: Path, application_id: int, user_version: int) -> None:
    path = tmp_path / "existing.sqlite3"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(f"PRAGMA application_id = {application_id}")
        connection.execute(f"PRAGMA user_version = {user_version}")
        connection.execute("CREATE TABLE notes (body TEXT NOT NULL)")
        connection.execute("INSERT INTO notes VALUES ('keep')")

    with pytest.raises(sqlite_workbench.SQLiteWorkbenchError, match="not a supported workbench"):
        await sqlite_workbench.open_sqlite_workbench(path)

    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT body FROM notes").fetchall() == [("keep",)]
        assert connection.execute("PRAGMA application_id").fetchone() == (application_id,)
        assert connection.execute("PRAGMA user_version").fetchone() == (user_version,)
        assert connection.execute("SELECT name FROM sqlite_schema").fetchall() == [("notes",)]


async def test_schema_creation_rolls_back_before_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "workbench.sqlite3"

    def fail(_connection: sqlite3.Connection) -> None:
        raise sqlite3.OperationalError("synthetic schema failure")

    with monkeypatch.context() as patches:
        patches.setattr(sqlite_workbench, "initialize_report_generations", fail)
        with pytest.raises(sqlite3.OperationalError, match="synthetic schema failure"):
            await sqlite_workbench.open_sqlite_workbench(path)

    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT name FROM sqlite_schema").fetchall() == []
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)

    reopened, owner = await sqlite_workbench.open_sqlite_workbench(path)
    assert owner.status == "active"
    assert owner.onboarding_seen == ()
    assert await sqlite_reports.list_reports(reopened, owner.account_id) == []
