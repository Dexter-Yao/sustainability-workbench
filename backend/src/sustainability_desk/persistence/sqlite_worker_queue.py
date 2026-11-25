# ABOUTME(en): Owns background-run scheduling and leases for the standalone SQLite workbench.
# ABOUTME(en): Write primitives share the caller's transaction with report and evidence writes.
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from uuid import UUID, uuid4

from sustainability_desk.persistence.sqlite_db import utc_timestamp

type MaterialRunKind = Literal["file_agent", "image_agent", "mapping"]
type WorkerRunKind = MaterialRunKind | Literal["report_generation"]
type WorkerOutcome = Literal["succeeded", "failed", "needs_attention"]


@dataclass(frozen=True, slots=True)
class WorkerRun:
    """Identify a worker run and its owning report independently of domain inputs."""

    id: UUID
    kind: WorkerRunKind
    account_id: UUID
    report_id: UUID
    scope_id: str | None = None


@dataclass(frozen=True, slots=True)
class WorkerLease:
    """Identify the current attempt and report the expiry observed at claim or renewal."""

    run: WorkerRun
    token: UUID
    attempt: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class RecoveredWorkerRun:
    """Report an expiry transition for callers that append domain events in the same write."""

    run: WorkerRun
    attempt: int
    failure_code: str | None


class WorkerLeaseLostError(RuntimeError):
    """The attempt cannot complete because the database no longer grants it the lease."""


def create_worker_queue_schema(connection: sqlite3.Connection) -> None:
    """Install scheduling tables after the owning reports table in a SQLite write."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS worker_runs (
            id TEXT PRIMARY KEY NOT NULL,
            kind TEXT NOT NULL CHECK (
                kind IN ('file_agent', 'image_agent', 'mapping', 'report_generation')
            ),
            account_id TEXT NOT NULL,
            report_id TEXT NOT NULL,
            scope_id TEXT,
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'needs_attention', 'superseded')),
            attempt INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL CHECK (max_attempts > 0),
            leased_by TEXT,
            lease_token TEXT,
            lease_expires_at TEXT,
            failure_code TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            updated_at TEXT NOT NULL,
            finished_at TEXT,
            FOREIGN KEY (report_id, account_id) REFERENCES reports (id, account_id)
                ON DELETE RESTRICT,
            CHECK (attempt BETWEEN 0 AND max_attempts),
            CHECK (status <> 'queued' OR attempt < max_attempts),
            CHECK (
                (kind = 'mapping' AND scope_id IS NOT NULL AND length(trim(scope_id)) > 0)
                OR (kind <> 'mapping' AND scope_id IS NULL)
            ),
            CHECK (
                (status = 'running' AND leased_by IS NOT NULL AND length(trim(leased_by)) > 0
                 AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)
                OR (status <> 'running' AND leased_by IS NULL
                    AND lease_token IS NULL AND lease_expires_at IS NULL)
            ),
            CHECK ((status NOT IN ('queued', 'running')) = (finished_at IS NOT NULL)),
            UNIQUE (id, report_id, account_id)
        ) STRICT
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS worker_runs_queued_idx ON worker_runs (kind, created_at, id) "
        "WHERE status = 'queued'"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS worker_runs_expiry_idx ON worker_runs (lease_expires_at) "
        "WHERE status = 'running'"
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _timestamp(value: datetime) -> str:
    return utc_timestamp(value)


def _lease_times(lease_seconds: int) -> tuple[str, str]:
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive")
    now = _utc_now()
    return _timestamp(now), _timestamp(now + timedelta(seconds=lease_seconds))


def _worker_run(row: sqlite3.Row) -> WorkerRun:
    return WorkerRun(
        id=UUID(row["id"]),
        kind=cast(WorkerRunKind, row["kind"]),
        account_id=UUID(row["account_id"]),
        report_id=UUID(row["report_id"]),
        scope_id=row["scope_id"],
    )


def _worker_lease(row: sqlite3.Row) -> WorkerLease:
    return WorkerLease(
        run=_worker_run(row),
        token=UUID(row["lease_token"]),
        attempt=row["attempt"],
        expires_at=datetime.fromisoformat(row["lease_expires_at"]),
    )


def enqueue_worker_run(
    connection: sqlite3.Connection, run: WorkerRun, *, max_attempts: int
) -> None:
    """Insert scheduling state in the same SQLite write as the validated domain inputs."""
    now = _timestamp(_utc_now())
    connection.execute(
        """
        INSERT INTO worker_runs
            (id, kind, account_id, report_id, scope_id, max_attempts, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(run.id), run.kind, str(run.account_id), str(run.report_id), run.scope_id,
            max_attempts, now, now,
        ),
    )


def next_material_run(
    connection: sqlite3.Connection,
    *,
    kind: MaterialRunKind,
    report_id: UUID | None = None,
    scope_id: str | None = None,
) -> UUID | None:
    """Select the oldest queued material run in the write that will claim it."""
    row = connection.execute(
        """
        SELECT id FROM worker_runs
        WHERE kind = :kind AND status = 'queued'
          AND (:report_id IS NULL OR report_id = :report_id)
          AND (:scope_id IS NULL OR scope_id = :scope_id)
          AND EXISTS (SELECT 1 FROM reports WHERE reports.id = worker_runs.report_id
                      AND reports.status = 'active')
        ORDER BY created_at, id
        LIMIT 1
        """,
        {
            "kind": kind,
            "report_id": str(report_id) if report_id is not None else None,
            "scope_id": scope_id,
        },
    ).fetchone()
    return UUID(row["id"]) if row is not None else None


def claim_worker_run(
    connection: sqlite3.Connection, run_id: UUID, *, worker_id: str, lease_seconds: int
) -> WorkerLease | None:
    """Claim an eligible run selected by its domain caller within this SQLite write.

    Report generation callers select only runs whose material snapshot and required
    evidence are current and ready, using this same connection before claiming.
    """
    now, expiry = _lease_times(lease_seconds)
    row = connection.execute(
        """
        UPDATE worker_runs
        SET status = 'running', attempt = attempt + 1, leased_by = ?, lease_token = ?,
            lease_expires_at = ?, started_at = coalesce(started_at, ?), updated_at = ?
        WHERE id = ? AND status = 'queued'
        RETURNING id, kind, account_id, report_id, scope_id, lease_token, attempt, lease_expires_at
        """,
        (worker_id, str(uuid4()), expiry, now, now, str(run_id)),
    ).fetchone()
    return _worker_lease(row) if row is not None else None


_ACTIVE_LEASE = """
    id = :id AND kind = :kind AND account_id = :account_id AND report_id = :report_id
    AND scope_id IS :scope_id AND status = 'running' AND attempt = :attempt
    AND lease_token = :token AND lease_expires_at > :now
"""


def _lease_params(lease: WorkerLease, now: str) -> dict[str, str | int | None]:
    return {
        "id": str(lease.run.id),
        "kind": lease.run.kind,
        "account_id": str(lease.run.account_id),
        "report_id": str(lease.run.report_id),
        "scope_id": lease.run.scope_id,
        "attempt": lease.attempt,
        "token": str(lease.token),
        "now": now,
    }


def renew_worker_run(
    connection: sqlite3.Connection, lease: WorkerLease, *, lease_seconds: int
) -> WorkerLease | None:
    """Extend a still-current lease without shortening it or reviving an expired attempt."""
    now, expiry = _lease_times(lease_seconds)
    row = connection.execute(
        f"""
        UPDATE worker_runs
        SET lease_expires_at = max(lease_expires_at, :expiry), updated_at = :now
        WHERE {_ACTIVE_LEASE}
        RETURNING lease_expires_at
        """,
        _lease_params(lease, now) | {"expiry": expiry},
    ).fetchone()
    return replace(lease, expires_at=datetime.fromisoformat(row["lease_expires_at"])) if row else None


def complete_worker_run(connection: sqlite3.Connection, lease: WorkerLease) -> None:
    """Fence completion before applying domain effects in the same SQLite write.

    Callers must let a lost lease or failed domain write abort the transaction.
    """
    settle_worker_run(connection, lease, outcome="succeeded")


def active_worker_lease(
    connection: sqlite3.Connection, run_id: UUID, token: UUID, kind: WorkerRunKind
) -> WorkerLease:
    """Resolve a live attempt in the transaction that will apply its effects."""
    row = connection.execute(
        """
        SELECT * FROM worker_runs
        WHERE id = ? AND kind = ? AND status = 'running' AND lease_token = ?
          AND lease_expires_at > ?
        """,
        (str(run_id), kind, str(token), _timestamp(_utc_now())),
    ).fetchone()
    if not row:
        raise WorkerLeaseLostError(str(run_id))
    return _worker_lease(row)


def settle_worker_run(
    connection: sqlite3.Connection,
    lease: WorkerLease,
    *,
    outcome: WorkerOutcome,
    failure_code: str | None = None,
    retryable: bool = False,
) -> str:
    """Record an attempt outcome, requeueing only failed runs with remaining attempts."""
    now = _timestamp(_utc_now())
    updated = connection.execute(
        f"""
        UPDATE worker_runs
        SET status = CASE WHEN :retry AND attempt < max_attempts THEN 'queued' ELSE :outcome END,
            leased_by = NULL, lease_token = NULL, lease_expires_at = NULL,
            finished_at = CASE WHEN :retry AND attempt < max_attempts THEN NULL ELSE :now END,
            failure_code = :failure_code, updated_at = :now
        WHERE {_ACTIVE_LEASE}
        RETURNING status
        """,
        _lease_params(lease, now) | {
            "outcome": outcome, "retry": retryable and outcome == "failed", "failure_code": failure_code,
        },
    ).fetchone()
    if updated is None:
        raise WorkerLeaseLostError(str(lease.run.id))
    return updated["status"]


def supersede_worker_run(connection: sqlite3.Connection, run_id: UUID) -> None:
    """Invalidate a run and its lease while retaining the old domain record."""
    now = _timestamp(_utc_now())
    connection.execute(
        """
        UPDATE worker_runs SET status = 'superseded', leased_by = NULL, lease_token = NULL,
            lease_expires_at = NULL, finished_at = coalesce(finished_at, ?), updated_at = ?
        WHERE id = ? AND status IN ('queued', 'running', 'succeeded', 'needs_attention')
        """,
        (now, now, str(run_id)),
    )


def recover_expired_worker_runs(connection: sqlite3.Connection) -> tuple[RecoveredWorkerRun, ...]:
    """Requeue interrupted runs with attempts left and fail exhausted runs in this write."""
    now = _timestamp(_utc_now())
    rows = connection.execute(
        """
        UPDATE worker_runs
        SET status = CASE WHEN attempt < max_attempts THEN 'queued' ELSE 'failed' END,
            leased_by = NULL, lease_token = NULL, lease_expires_at = NULL,
            failure_code = CASE WHEN attempt < max_attempts THEN NULL
                                ELSE 'lease_expired_after_max_attempts' END,
            finished_at = CASE WHEN attempt < max_attempts THEN NULL ELSE :now END,
            updated_at = :now
        WHERE status = 'running' AND lease_expires_at <= :now
        RETURNING id, kind, account_id, report_id, scope_id, attempt, failure_code
        """,
        {"now": now},
    )
    return tuple(
        RecoveredWorkerRun(_worker_run(row), row["attempt"], row["failure_code"])
        for row in rows
    )
