# ABOUTME(en): Verify worker leases with real, independent SQLite connections and a fixed clock.
# ABOUTME(en): Synthetic report ownership and effects isolate scheduling from domain writes.
from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from sustainability_desk.persistence import sqlite_worker_queue as queue
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase

_ACCOUNT = uuid4()
_OTHER_ACCOUNT = uuid4()
_REPORT = uuid4()
_OTHER_REPORT = uuid4()
_START = datetime(2026, 11, 25, 1, 2, 3, 456789, tzinfo=UTC)

type LedgerRow = tuple[str, int, str | None, str | None, str | None, str | None, str | None]


@pytest.fixture
async def queue_db(tmp_path: Path) -> Path:
    path = tmp_path / "worker.sqlite3"

    def initialize(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE TABLE reports (id TEXT PRIMARY KEY, account_id TEXT, status TEXT NOT NULL DEFAULT 'active', UNIQUE (id, account_id))"
        )
        connection.executemany(
            "INSERT INTO reports (id, account_id) VALUES (?, ?)",
            [(str(_REPORT), str(_ACCOUNT)), (str(_OTHER_REPORT), str(_OTHER_ACCOUNT))],
        )
        queue.create_worker_queue_schema(connection)
        connection.execute(
            "CREATE TABLE synthetic_results (run_id TEXT PRIMARY KEY REFERENCES worker_runs(id))"
        )

    await SQLiteDatabase(path).write(initialize)
    return path


@pytest.fixture
def advance(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], datetime]:
    now = _START
    monkeypatch.setattr(queue, "_utc_now", lambda: now)

    def move(seconds: int) -> datetime:
        nonlocal now
        now += timedelta(seconds=seconds)
        return now

    return move


def _run(kind: queue.WorkerRunKind = "file_agent", scope_id: str | None = None) -> queue.WorkerRun:
    return queue.WorkerRun(uuid4(), kind, _ACCOUNT, _REPORT, scope_id)


def _claim(connection: sqlite3.Connection, run_id: UUID, worker: str) -> queue.WorkerLease | None:
    return queue.claim_worker_run(connection, run_id, worker_id=worker, lease_seconds=10)


async def _start_run(database: SQLiteDatabase, *, max_attempts: int) -> queue.WorkerLease:
    run = _run()

    def start(connection: sqlite3.Connection) -> queue.WorkerLease:
        queue.enqueue_worker_run(connection, run, max_attempts=max_attempts)
        lease = _claim(connection, run.id, "worker-a")
        assert lease is not None
        return lease

    return await database.write(start)


def _ledger(connection: sqlite3.Connection, run_id: UUID) -> LedgerRow:
    row = connection.execute(
        """
        SELECT status, attempt, leased_by, lease_token, lease_expires_at, failure_code, finished_at
        FROM worker_runs WHERE id = ?
        """,
        (str(run_id),),
    ).fetchone()
    assert row is not None
    return (
        row["status"], row["attempt"], row["leased_by"], row["lease_token"],
        row["lease_expires_at"], row["failure_code"], row["finished_at"],
    )


@pytest.mark.parametrize(
    ("kind", "scope_id"), [("file_agent", None), ("image_agent", None), ("mapping", "board")]
)
async def test_two_workers_claim_one_material_run(
    queue_db: Path,
    advance: Callable[[int], datetime],
    kind: queue.MaterialRunKind,
    scope_id: str | None,
) -> None:
    database = SQLiteDatabase(queue_db)
    run = _run(kind, scope_id)
    await database.write(
        lambda connection: queue.enqueue_worker_run(connection, run, max_attempts=2)
    )
    contenders = asyncio.Barrier(2)

    async def race(worker: str) -> queue.WorkerLease | None:
        def claim(connection: sqlite3.Connection) -> queue.WorkerLease | None:
            run_id = queue.next_material_run(
                connection, kind=kind, report_id=_REPORT, scope_id=scope_id
            )
            return _claim(connection, run_id, worker) if run_id is not None else None

        await contenders.wait()
        return await SQLiteDatabase(queue_db).write(claim)

    leases = await asyncio.gather(race("worker-a"), race("worker-b"))
    (winner,) = [lease for lease in leases if lease is not None]
    assert winner.run == run
    assert winner.attempt == 1
    assert winner.expires_at == advance(0) + timedelta(seconds=10)
    assert await database.read(lambda connection: _ledger(connection, run.id)) == (
        "running", 1, "worker-a" if leases[0] else "worker-b", str(winner.token),
        "2026-11-25T01:02:13.456789+00:00", None, None,
    )


async def test_material_selection_preserves_oldest_first_within_report_and_mapping_scope(
    queue_db: Path, advance: Callable[[int], datetime]
) -> None:
    database = SQLiteDatabase(queue_db)
    other_report = replace(
        _run("mapping", "board"), account_id=_OTHER_ACCOUNT, report_id=_OTHER_REPORT
    )
    other_scope = _run("mapping", "workers")
    first = _run("mapping", "board")
    second = _run("mapping", "board")

    def enqueue(connection: sqlite3.Connection) -> None:
        for run in (other_report, other_scope, first, second):
            queue.enqueue_worker_run(connection, run, max_attempts=1)
            advance(1)

    def claim(connection: sqlite3.Connection) -> list[UUID]:
        def select_run() -> UUID | None:
            return queue.next_material_run(
                connection, kind="mapping", report_id=_REPORT, scope_id="board"
            )

        run_ids = []
        for _ in range(2):
            run_id = select_run()
            assert run_id is not None
            assert _claim(connection, run_id, "worker") is not None
            run_ids.append(run_id)
        assert select_run() is None
        return run_ids

    await database.write(enqueue)
    assert await database.write(claim) == [first.id, second.id]


async def test_report_caller_checks_readiness_and_claims_in_one_transaction(
    queue_db: Path,
) -> None:
    database = SQLiteDatabase(queue_db)
    run = _run("report_generation")

    def enqueue(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE synthetic_ready (run_id TEXT REFERENCES worker_runs(id))")
        queue.enqueue_worker_run(connection, run, max_attempts=2)

    def mark_ready(connection: sqlite3.Connection) -> None:
        connection.execute("INSERT INTO synthetic_ready VALUES (?)", (str(run.id),))

    def claim(connection: sqlite3.Connection) -> queue.WorkerLease | None:
        row = connection.execute(
            """
            SELECT run.id FROM worker_runs run JOIN synthetic_ready ready ON ready.run_id = run.id
            WHERE run.kind = 'report_generation' AND run.status = 'queued'
            """
        ).fetchone()
        return _claim(connection, UUID(row["id"]), "report-worker") if row is not None else None

    await database.write(enqueue)
    assert await database.write(claim) is None
    await database.write(mark_ready)
    contenders = await asyncio.gather(database.write(claim), SQLiteDatabase(queue_db).write(claim))
    (winner,) = [lease for lease in contenders if lease is not None]
    assert winner.run == run
    assert winner.attempt == 1


async def test_reopening_recovers_expired_attempt_and_rejects_its_late_completion(
    queue_db: Path, advance: Callable[[int], datetime]
) -> None:
    prior = await _start_run(SQLiteDatabase(queue_db), max_attempts=2)
    database = SQLiteDatabase(queue_db)
    assert await database.write(queue.recover_expired_worker_runs) == ()
    assert advance(10) == prior.expires_at

    with pytest.raises(queue.WorkerLeaseLostError):
        await database.write(lambda connection: queue.complete_worker_run(connection, prior))
    assert await database.write(
        lambda connection: queue.renew_worker_run(connection, prior, lease_seconds=10)
    ) is None

    assert await database.write(queue.recover_expired_worker_runs) == (
        queue.RecoveredWorkerRun(prior.run, 1, None),
    )
    current = await database.write(lambda connection: _claim(connection, prior.run.id, "worker-b"))
    assert current is not None
    assert current.run == prior.run
    assert current.attempt == 2
    assert current.token != prior.token
    assert current.expires_at == _START + timedelta(seconds=20)

    for rejected in (prior, replace(current, run=replace(current.run, account_id=_OTHER_ACCOUNT))):
        with pytest.raises(queue.WorkerLeaseLostError):
            await database.write(lambda connection: queue.complete_worker_run(connection, rejected))
    await database.write(lambda connection: queue.complete_worker_run(connection, current))
    with pytest.raises(queue.WorkerLeaseLostError):
        await database.write(lambda connection: queue.complete_worker_run(connection, current))
    assert await database.read(lambda connection: _ledger(connection, current.run.id)) == (
        "succeeded", 2, None, None, None, None, "2026-11-25T01:02:13.456789+00:00",
    )


async def test_expiry_uses_the_attempt_budget_and_is_reported_once_after_commit(
    queue_db: Path, advance: Callable[[int], datetime]
) -> None:
    lease = await _start_run(SQLiteDatabase(queue_db), max_attempts=1)
    database = SQLiteDatabase(queue_db)
    advance(10)

    recovered = await asyncio.gather(
        database.write(queue.recover_expired_worker_runs),
        SQLiteDatabase(queue_db).write(queue.recover_expired_worker_runs),
    )
    assert recovered[0] + recovered[1] == (
        queue.RecoveredWorkerRun(lease.run, 1, "lease_expired_after_max_attempts"),
    )
    assert await database.write(lambda connection: _claim(connection, lease.run.id, "worker-b")) is None
    assert await database.read(lambda connection: _ledger(connection, lease.run.id)) == (
        "failed", 1, None, None, None, "lease_expired_after_max_attempts",
        "2026-11-25T01:02:13.456789+00:00",
    )


async def test_renewal_extends_the_same_attempt_without_shortening_it(
    queue_db: Path, advance: Callable[[int], datetime]
) -> None:
    database = SQLiteDatabase(queue_db)
    lease = await _start_run(database, max_attempts=2)
    advance(5)

    def renew(connection: sqlite3.Connection, seconds: int) -> queue.WorkerLease | None:
        return queue.renew_worker_run(connection, lease, lease_seconds=seconds)

    assert await database.write(lambda connection: renew(connection, 1)) == lease
    renewed = await database.write(lambda connection: renew(connection, 10))
    assert renewed == replace(lease, expires_at=_START + timedelta(seconds=15))
    advance(5)
    assert await database.write(queue.recover_expired_worker_runs) == ()
    await database.write(lambda connection: queue.complete_worker_run(connection, lease))


async def test_completion_and_worker_effects_commit_or_roll_back_together(queue_db: Path) -> None:
    database = SQLiteDatabase(queue_db)
    lease = await _start_run(database, max_attempts=2)

    def complete(connection: sqlite3.Connection, effect_count: int) -> None:
        queue.complete_worker_run(connection, lease)
        connection.executemany(
            "INSERT INTO synthetic_results VALUES (?)", [(str(lease.run.id),)] * effect_count
        )

    def snapshot(connection: sqlite3.Connection) -> tuple[str, list[str]]:
        rows = connection.execute("SELECT run_id FROM synthetic_results").fetchall()
        return _ledger(connection, lease.run.id)[0], [row["run_id"] for row in rows]

    with pytest.raises(sqlite3.IntegrityError) as error:
        await database.write(lambda connection: complete(connection, 2))
    assert error.value.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY
    assert await database.read(snapshot) == ("running", [])
    await database.write(lambda connection: complete(connection, 1))
    assert await database.read(snapshot) == ("succeeded", [str(lease.run.id)])


async def test_queue_rejects_a_run_for_someone_elses_report(queue_db: Path) -> None:
    database = SQLiteDatabase(queue_db)
    assigned_to_wrong_account = replace(_run(), account_id=_OTHER_ACCOUNT)
    with pytest.raises(sqlite3.IntegrityError) as error:
        await database.write(
            lambda connection: queue.enqueue_worker_run(connection, assigned_to_wrong_account, max_attempts=2)
        )
    assert error.value.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY
