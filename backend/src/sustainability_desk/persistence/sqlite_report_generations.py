# ABOUTME(en): Stores frozen report-generation inputs and applies a fenced SQLite completion.
# ABOUTME(en): The caller owns evidence eligibility and renders files before the database write.
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from sustainability_desk.accounts.service import CapabilityDeniedError, report_capabilities
from sustainability_desk.contract.knowledge_packages import KnowledgePackage
from sustainability_desk.contract.report_profiles import knowledge_package_for_profile
from sustainability_desk.contract.stored_report_state import StoredReportStateV4
from sustainability_desk.persistence import sqlite_reports, sqlite_worker_queue
from sustainability_desk.persistence.lightweight_report_generations import (
    PlannedReportRevision,
    ReportArtifactRecord,
    ReportArtifactWrite,
    ReportGenerationConflictError,
    ReportGenerationLease,
    ReportGenerationLeaseError,
    ReportGenerationPersistenceError,
    ReportRevisionRecord,
    _validate_completion,
    _validate_expected_blocks,
)
from sustainability_desk.persistence.reports import ReportSummary
from sustainability_desk.persistence.sqlite_accounts import get_account_context_for_account
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase
from sustainability_desk.persistence.sqlite_worker_queue import (
    WorkerLease,
    WorkerLeaseLostError,
    WorkerRun,
)


@dataclass(frozen=True, slots=True)
class ReportGenerationInputs:
    """Identify the approved evidence, report state and model used by one run."""

    material_set_snapshot_id: UUID
    base_report_state_seq: int
    input_fingerprint: str
    model_id: str
    expected_block_ids: tuple[str, ...]


_BLOCK_IDS = TypeAdapter(tuple[str, ...])


def initialize_report_generations(connection: sqlite3.Connection) -> None:
    """Install the report-generation tables after the report and queue tables."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS lightweight_report_generation_inputs (
            run_id TEXT NOT NULL PRIMARY KEY REFERENCES worker_runs (id) ON DELETE RESTRICT,
            material_set_snapshot_id TEXT NOT NULL,
            base_report_state_seq INTEGER NOT NULL CHECK (base_report_state_seq >= 1),
            input_fingerprint TEXT NOT NULL,
            model_id TEXT NOT NULL CHECK (length(trim(model_id)) > 0),
            expected_block_ids TEXT NOT NULL CHECK (json_type(expected_block_ids) = 'array')
        ) STRICT
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS worker_report_generation_one_active_idx
        ON worker_runs (report_id)
        WHERE kind = 'report_generation' AND status IN ('queued', 'running')
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS lightweight_report_revisions (
            id TEXT NOT NULL PRIMARY KEY,
            report_id TEXT NOT NULL REFERENCES reports (id) ON DELETE RESTRICT,
            generation_run_id TEXT NOT NULL UNIQUE
                REFERENCES lightweight_report_generation_inputs (run_id) ON DELETE RESTRICT,
            revision INTEGER NOT NULL CHECK (revision >= 1),
            report_state_seq INTEGER NOT NULL CHECK (report_state_seq >= 1),
            content_fingerprint TEXT NOT NULL,
            state_payload TEXT NOT NULL CHECK (json_type(state_payload) = 'object'),
            block_results TEXT NOT NULL CHECK (json_type(block_results) = 'array'),
            export_blocking_issues TEXT NOT NULL CHECK (json_type(export_blocking_issues) = 'array'),
            created_at TEXT NOT NULL,
            UNIQUE (report_id, revision)
        ) STRICT
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS lightweight_report_artifacts (
            id TEXT NOT NULL PRIMARY KEY,
            report_revision_id TEXT NOT NULL
                REFERENCES lightweight_report_revisions (id) ON DELETE RESTRICT,
            kind TEXT NOT NULL CHECK (kind IN ('word', 'review', 'internal_audit')),
            filename TEXT NOT NULL,
            media_type TEXT NOT NULL,
            content_fingerprint TEXT NOT NULL,
            storage_ref TEXT NOT NULL,
            UNIQUE (report_revision_id, kind)
        ) STRICT
        """
    )


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _require_generation_access(
    connection: sqlite3.Connection, account_id: UUID, report_id: UUID
) -> ReportSummary:
    summary = sqlite_reports.get_report_summary(connection, account_id, report_id)
    context = get_account_context_for_account(connection, account_id)
    capabilities = report_capabilities(
        context,
        created_under_profile_id=summary.created_under_profile_id,
        report_profile_id=summary.report_profile_id,
    )
    if not capabilities["can_generate"]:
        raise CapabilityDeniedError("当前 Account 无权生成该报告")
    return summary


def enqueue_frozen_report_generation(
    connection: sqlite3.Connection,
    run: WorkerRun,
    inputs: ReportGenerationInputs,
    *,
    max_attempts: int,
) -> None:
    """Queue caller-validated evidence and its frozen inputs in the same write.

    The report adapter must establish actual material eligibility and request
    idempotency before calling this primitive.
    """
    if not connection.in_transaction:
        raise RuntimeError("A frozen report generation requires an active write transaction")
    if run.kind != "report_generation":
        raise ValueError("Only whole-report generation can freeze report inputs")
    _validate_expected_blocks(inputs.expected_block_ids)
    if not inputs.model_id.strip():
        raise ValueError("A frozen report generation requires a model")
    _require_generation_access(connection, run.account_id, run.report_id)
    current = sqlite_reports.read_lightweight_v4_state(connection, run.account_id, run.report_id)
    if current.state_seq != inputs.base_report_state_seq:
        raise ReportGenerationConflictError("报告输入已变化，请刷新后重新生成")
    if connection.execute(
        """
        SELECT 1 FROM worker_runs
        WHERE report_id = ? AND kind = 'report_generation' AND status IN ('queued', 'running')
        """,
        (str(run.report_id),),
    ).fetchone():
        raise ReportGenerationConflictError("当前报告已有生成或更新任务")
    sqlite_worker_queue.enqueue_worker_run(connection, run, max_attempts=max_attempts)
    connection.execute(
        """
        INSERT INTO lightweight_report_generation_inputs (
            run_id, material_set_snapshot_id, base_report_state_seq,
            input_fingerprint, model_id, expected_block_ids
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            str(run.id),
            str(inputs.material_set_snapshot_id),
            inputs.base_report_state_seq,
            inputs.input_fingerprint,
            inputs.model_id,
            _json(inputs.expected_block_ids),
        ),
    )


def _load_frozen_run(connection: sqlite3.Connection, run: WorkerRun) -> sqlite3.Row:
    row = connection.execute(
        """
        SELECT i.*, w.lease_expires_at
        FROM lightweight_report_generation_inputs i JOIN worker_runs w ON w.id = i.run_id
        WHERE w.id = ? AND w.account_id = ? AND w.report_id = ? AND w.kind = 'report_generation'
        """,
        (str(run.id), str(run.account_id), str(run.report_id)),
    ).fetchone()
    if row is None:
        raise ReportGenerationLeaseError("报告生成运行与冻结租约输入不一致")
    return row


def _lease_with_frozen_inputs(worker: WorkerLease, row: sqlite3.Row) -> ReportGenerationLease:
    return ReportGenerationLease(
        run_id=worker.run.id,
        lease_token=worker.token,
        account_id=worker.run.account_id,
        report_id=worker.run.report_id,
        material_set_snapshot_id=UUID(row["material_set_snapshot_id"]),
        base_report_state_seq=row["base_report_state_seq"],
        input_fingerprint=row["input_fingerprint"],
        model_id=row["model_id"],
        expected_block_ids=_BLOCK_IDS.validate_json(row["expected_block_ids"]),
        attempt=worker.attempt,
    )


def bind_report_generation_lease(
    connection: sqlite3.Connection, worker: WorkerLease
) -> ReportGenerationLease:
    """Read the frozen inputs in the same write that claimed an eligible report run."""
    if worker.run.kind != "report_generation":
        raise ReportGenerationLeaseError("租约不属于报告级生成")
    return _lease_with_frozen_inputs(worker, _load_frozen_run(connection, worker.run))


def _next_revision(connection: sqlite3.Connection, report_id: UUID) -> int:
    return connection.execute(
        "SELECT coalesce(max(revision), 0) + 1 FROM lightweight_report_revisions WHERE report_id = ?",
        (str(report_id),),
    ).fetchone()[0]


async def plan_next_revision(
    database: SQLiteDatabase, *, lease: ReportGenerationLease
) -> PlannedReportRevision:
    """Assign a revision identity before rendering; completion rechecks the ordinal."""
    def read(connection: sqlite3.Connection) -> PlannedReportRevision:
        _require_generation_access(connection, lease.account_id, lease.report_id)
        return PlannedReportRevision(uuid4(), _next_revision(connection, lease.report_id))

    return await database.read(read)


def _finish_worker_run(connection: sqlite3.Connection, lease: ReportGenerationLease) -> None:
    run = WorkerRun(lease.run_id, "report_generation", lease.account_id, lease.report_id)
    row = _load_frozen_run(connection, run)
    expires_at = row["lease_expires_at"]
    if expires_at is None:
        raise ReportGenerationLeaseError(str(lease.run_id))
    worker = WorkerLease(run, lease.lease_token, lease.attempt, datetime.fromisoformat(expires_at))
    if lease != _lease_with_frozen_inputs(worker, row):
        raise ReportGenerationLeaseError("报告生成运行与冻结租约输入不一致")
    try:
        sqlite_worker_queue.complete_worker_run(connection, worker)
    except WorkerLeaseLostError as error:
        raise ReportGenerationLeaseError(str(lease.run_id)) from error


async def complete_generation(
    database: SQLiteDatabase,
    *,
    lease: ReportGenerationLease,
    planned_revision: PlannedReportRevision,
    state: StoredReportStateV4,
    content_fingerprint: str,
    block_results: tuple[dict, ...],
    artifacts: tuple[ReportArtifactWrite, ...],
    package: KnowledgePackage,
    export_blocking_issues: tuple[str, ...] = (),
) -> int:
    """Commit the fenced report state, revision, references and audit together.

    The worker must render and verify deliverable files before calling this
    method. A blocked export still commits the report and records the reason.
    """
    _validate_completion(
        expected_block_ids=lease.expected_block_ids,
        content_fingerprint=content_fingerprint,
        block_results=block_results,
        artifacts=artifacts,
        package=package,
        export_blocked=bool(export_blocking_issues),
    )

    def write(connection: sqlite3.Connection) -> int:
        summary = _require_generation_access(connection, lease.account_id, lease.report_id)
        if knowledge_package_for_profile(summary.report_profile_id) != package:
            raise ReportGenerationConflictError("报告适用合同已变化")
        _finish_worker_run(connection, lease)
        if _next_revision(connection, lease.report_id) != planned_revision.revision:
            raise ReportGenerationConflictError("报告 revision 序号已变化")
        new_seq = sqlite_reports.compare_and_set_report_state(
            connection, lease.report_id, lease.base_report_state_seq, state
        )
        if new_seq is None:
            raise ReportGenerationConflictError("报告输入在生成期间发生变化，未覆盖当前版本")
        revision_id = str(planned_revision.revision_id)
        connection.execute(
            """
            INSERT INTO lightweight_report_revisions (
                id, report_id, generation_run_id, revision, report_state_seq, content_fingerprint,
                state_payload, block_results, export_blocking_issues, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                revision_id,
                str(lease.report_id),
                str(lease.run_id),
                planned_revision.revision,
                new_seq,
                content_fingerprint,
                _json(state.model_dump(mode="json", by_alias=True)),
                _json(block_results),
                _json(export_blocking_issues),
                datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            ),
        )
        connection.executemany(
            """
            INSERT INTO lightweight_report_artifacts (
                id, report_revision_id, kind, filename, media_type, content_fingerprint, storage_ref
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (
                    str(item.artifact_id),
                    revision_id,
                    item.kind,
                    item.filename,
                    item.media_type,
                    item.content_fingerprint,
                    item.storage_ref,
                )
                for item in artifacts
            ),
        )
        sqlite_reports.append_report_event(
            connection,
            lease.report_id,
            actor="system",
            event_type="report_saved",
            payload={
                "runId": str(lease.run_id),
                "revisionId": revision_id,
                "stateSeq": new_seq,
                "exportBlocked": bool(export_blocking_issues),
            },
        )
        return new_seq

    return await database.write(write)


async def revision_state(
    database: SQLiteDatabase, *, account_id: UUID, report_id: UUID, revision_id: UUID
) -> ReportRevisionRecord:
    """Read the frozen baseline of an owned, successfully committed generation."""
    def read(connection: sqlite3.Connection) -> ReportRevisionRecord:
        row = connection.execute(
            """
            SELECT v.id, v.revision, v.report_state_seq, v.generation_run_id,
                   v.content_fingerprint, v.state_payload, v.created_at
            FROM lightweight_report_revisions v
            JOIN worker_runs w ON w.id = v.generation_run_id AND w.report_id = v.report_id
            WHERE v.id = ? AND v.report_id = ? AND w.account_id = ?
              AND w.kind = 'report_generation' AND w.status = 'succeeded'
            """,
            (str(revision_id), str(report_id), str(account_id)),
        ).fetchone()
        if row is None:
            raise ReportGenerationPersistenceError("报告修订不存在")
        return ReportRevisionRecord(
            revision_id=UUID(row["id"]),
            revision=row["revision"],
            report_state_seq=row["report_state_seq"],
            generation_run_id=UUID(row["generation_run_id"]),
            content_fingerprint=row["content_fingerprint"],
            state=StoredReportStateV4.model_validate_json(row["state_payload"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    return await database.read(read)


async def artifact_download_target(
    database: SQLiteDatabase, *, account_id: UUID, report_id: UUID, artifact_id: UUID
) -> ReportArtifactRecord:
    """Resolve only a customer-visible reference belonging to the requested report."""
    def read(connection: sqlite3.Connection) -> ReportArtifactRecord:
        row = connection.execute(
            """
            SELECT a.id, a.report_revision_id, v.generation_run_id, a.kind, a.filename,
                   a.media_type, a.content_fingerprint, a.storage_ref
            FROM lightweight_report_artifacts a
            JOIN lightweight_report_revisions v ON v.id = a.report_revision_id
            JOIN worker_runs w ON w.id = v.generation_run_id AND w.report_id = v.report_id
            WHERE a.id = ? AND v.report_id = ? AND w.account_id = ?
              AND w.kind = 'report_generation' AND w.status = 'succeeded'
              AND a.kind IN ('word', 'review')
            """,
            (str(artifact_id), str(report_id), str(account_id)),
        ).fetchone()
        if row is None:
            raise ReportGenerationPersistenceError("报告交付物不存在")
        return ReportArtifactRecord(
            artifact_id=UUID(row["id"]),
            report_revision_id=UUID(row["report_revision_id"]),
            generation_run_id=UUID(row["generation_run_id"]),
            kind=row["kind"],
            filename=row["filename"],
            media_type=row["media_type"],
            content_fingerprint=row["content_fingerprint"],
            storage_ref=row["storage_ref"],
        )

    return await database.read(read)
