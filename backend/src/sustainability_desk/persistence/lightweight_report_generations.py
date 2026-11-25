# ABOUTME(en): Stores frozen report-generation inputs and applies a fenced SQLite completion.
# ABOUTME(en): The caller owns evidence eligibility and renders files before the database write.
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from sustainability_desk.accounts.service import CapabilityDeniedError, report_capabilities
from sustainability_desk.contract.knowledge_packages import KnowledgePackage
from sustainability_desk.contract.report_profiles import knowledge_package_for_profile
from sustainability_desk.contract.stored_report_state import StoredReportStateV4
from sustainability_desk.material.workspace import (
    active_binding_fingerprint,
    has_active_semantic_material,
    pending_file_description_count,
)
from sustainability_desk.persistence.material_intake import read_report_file_declarations
from sustainability_desk.persistence import reports, sqlite_worker_queue
from sustainability_desk.accounts.service import AccountEntitlementError, AccountNotFoundError
from sustainability_desk.contract.compiled_definition import load_compiled_report_definition
from sustainability_desk.contract.report_generation import ReportGenerationStatus
from sustainability_desk.material.mapping.snapshot import MaterialSetSnapshot
from sustainability_desk.persistence.reports import ReportNotFoundError, ReportSummary
from sustainability_desk.persistence.sqlite_accounts import get_account_context_for_account
from sustainability_desk.persistence.sqlite_db import (
    SQLiteDatabase, execute, fetch_all, fetch_one, fetch_value, utc_timestamp,
)
from sustainability_desk.persistence.sqlite_worker_queue import (
    WorkerLease,
    WorkerLeaseLostError,
    WorkerRun,
)


class ReportGenerationPersistenceError(RuntimeError):
    """报告级生成运行或 Report revision 不满足持久化边界。"""


class ReportGenerationConflictError(ReportGenerationPersistenceError):
    """同一报告已有运行，或客户端基于的 Report state 已变化。"""


class ReportGenerationLeaseError(ReportGenerationPersistenceError):
    """worker 不再持有有效报告生成租约。"""


@dataclass(frozen=True)
class ReportGenerationRunRecord:
    run_id: UUID
    account_id: UUID
    report_id: UUID
    material_set_snapshot_id: UUID
    base_report_state_seq: int
    input_fingerprint: str
    idempotency_key: UUID
    #: 本次运行实际使用的生成模型；由入队边界定值，worker 不再各自读环境。
    model_id: str
    status: ReportGenerationStatus
    expected_block_ids: tuple[str, ...]
    block_results: tuple[dict, ...]
    result_report_state_seq: int | None
    result_revision_id: UUID | None
    failure_code: str | None
    started_at: datetime | None


@dataclass(frozen=True)
class ReportGenerationLease:
    run_id: UUID
    lease_token: UUID
    account_id: UUID
    report_id: UUID
    material_set_snapshot_id: UUID
    base_report_state_seq: int
    input_fingerprint: str
    #: 入队时定值的生成模型；worker 按租约执行，不在自己进程里重新解析环境变量，
    #: 否则同一运行可能被不同环境的 worker 用不同模型执行。
    model_id: str
    expected_block_ids: tuple[str, ...]
    attempt: int


@dataclass(frozen=True)
class PlannedReportRevision:
    revision_id: UUID
    revision: int


@dataclass(frozen=True)
class ReportRevisionRecord:
    """One immutable report revision as committed by a successful generation run."""

    revision_id: UUID
    revision: int
    report_state_seq: int
    generation_run_id: UUID
    content_fingerprint: str
    state: StoredReportStateV4
    created_at: datetime


@dataclass(frozen=True)
class ReportArtifactWrite:
    artifact_id: UUID
    kind: Literal["word", "review", "internal_audit"]
    filename: str
    media_type: str
    content_fingerprint: str
    storage_ref: str


@dataclass(frozen=True)
class ReportArtifactRecord:
    artifact_id: UUID
    report_revision_id: UUID
    generation_run_id: UUID
    kind: Literal["word", "review", "internal_audit"]
    filename: str
    media_type: str
    content_fingerprint: str
    storage_ref: str


@dataclass(frozen=True)
class InternalAuditArtifactRecord:
    """受限内部审计包的最小定位信息；不包含正文、trace 或客户资料。"""

    artifact: ReportArtifactRecord
    account_id: UUID
    report_id: UUID
    report_title: str
    account_email: str
    created_at: datetime


_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED_ARTIFACT_KINDS = frozenset(
    {"word", "review", "internal_audit"}
)


def _validate_expected_blocks(expected_block_ids: tuple[str, ...]) -> None:
    if not expected_block_ids:
        raise ValueError("报告级生成必须至少包含一个 Block")
    if (
        any(not block_id.strip() for block_id in expected_block_ids)
        or len(expected_block_ids) != len(set(expected_block_ids))
    ):
        raise ValueError("报告级生成 Block 清单包含空值或重复身份")


def _validate_completion(
    *,
    expected_block_ids: tuple[str, ...],
    content_fingerprint: str,
    block_results: tuple[dict, ...],
    artifacts: tuple[ReportArtifactWrite, ...],
    package: KnowledgePackage,
    export_blocked: bool = False,
) -> None:
    if _SHA256_PATTERN.fullmatch(content_fingerprint) is None:
        raise ValueError("报告正文指纹无效")
    result_ids = [item.get("blockId") for item in block_results]
    if (
        set(result_ids) != set(expected_block_ids)
        or len(result_ids) != len(set(result_ids))
        or len(result_ids) != len(expected_block_ids)
    ):
        raise ValueError("生成结果必须完整覆盖全部适用 Block")

    # 受控省略对两类块成立：无可披露资料的表格，以及合同声明 omit_if_unsupported 的
    # 证据门控块（段落亦可）；其余段落必须 ready。资格以编译合同为准，不信任结果自述。
    material_gated_ids = frozenset(
        contract.block_id
        for contract in load_compiled_report_definition(package).generation_contracts.values()
        if contract.absence_behavior == "omit_if_unsupported"
    )

    def _accepted_result(item: dict) -> bool:
        if item.get("status") == "ready":
            return True
        if item.get("status") != "omitted":
            return False
        if not (isinstance(item.get("reason"), str) and item["reason"].strip()):
            return False
        return item.get("kind") == "table" or item.get("blockId") in material_gated_ids

    if any(not _accepted_result(item) for item in block_results):
        raise ValueError("适用 Block 必须成功生成或形成受控表格省略")

    artifact_kinds = [artifact.kind for artifact in artifacts]
    if export_blocked:
        # 导出闸阻断时正文照常保存，但不得产出任何客户可见交付物。
        if artifacts:
            raise ValueError("导出闸阻断的报告不得携带交付物")
        return
    if (
        set(artifact_kinds) != _REQUIRED_ARTIFACT_KINDS
        or len(artifact_kinds) != len(set(artifact_kinds))
    ):
        raise ValueError("成功报告必须同时具有三类交付物")
    artifact_ids = [artifact.artifact_id for artifact in artifacts]
    if len(artifact_ids) != len(set(artifact_ids)):
        raise ValueError("报告交付物身份不得重复")
    for artifact in artifacts:
        if (
            not artifact.filename.strip()
            or not artifact.media_type.strip()
            or not artifact.storage_ref.strip()
            or _SHA256_PATTERN.fullmatch(artifact.content_fingerprint) is None
        ):
            raise ValueError("报告交付物元数据或内容指纹无效")


@dataclass(frozen=True, slots=True)
class ReportGenerationInputs:
    """Identify the approved evidence, report state and model used by one run."""

    material_set_snapshot_id: UUID
    base_report_state_seq: int
    input_fingerprint: str
    model_id: str
    expected_block_ids: tuple[str, ...]
    idempotency_key: UUID


_BLOCK_IDS = TypeAdapter(tuple[str, ...])


def initialize_report_generations(connection: sqlite3.Connection) -> None:
    """Install the report-generation tables after the report and queue tables."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS lightweight_report_generation_inputs (
            run_id TEXT NOT NULL PRIMARY KEY REFERENCES worker_runs (id) ON DELETE RESTRICT,
            material_set_snapshot_id TEXT NOT NULL REFERENCES material_set_snapshots(id),
            report_id TEXT NOT NULL REFERENCES reports(id),
            idempotency_key TEXT NOT NULL,
            base_report_state_seq INTEGER NOT NULL CHECK (base_report_state_seq >= 1),
            input_fingerprint TEXT NOT NULL,
            model_id TEXT NOT NULL CHECK (length(trim(model_id)) > 0),
            expected_block_ids TEXT NOT NULL CHECK (json_type(expected_block_ids) = 'array'),
            UNIQUE (report_id, idempotency_key)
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
    summary = reports.read_report_summary(connection, account_id, report_id)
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
    current = reports.read_lightweight_v4_state(connection, run.account_id, run.report_id)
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
            input_fingerprint, model_id, expected_block_ids, report_id, idempotency_key
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(run.id),
            str(inputs.material_set_snapshot_id),
            inputs.base_report_state_seq,
            inputs.input_fingerprint,
            inputs.model_id,
            _json(inputs.expected_block_ids), str(run.report_id), str(inputs.idempotency_key),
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


def _active_attempt(connection: sqlite3.Connection, lease: ReportGenerationLease) -> WorkerLease:
    try:
        worker = sqlite_worker_queue.active_worker_lease(
            connection, lease.run_id, lease.lease_token, "report_generation"
        )
    except WorkerLeaseLostError as error:
        raise ReportGenerationLeaseError(str(lease.run_id)) from error
    if lease != bind_report_generation_lease(connection, worker):
        raise ReportGenerationLeaseError("报告生成运行与冻结租约输入不一致")
    return worker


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
        worker = _active_attempt(connection, lease)
        if _snapshot_readiness(connection, worker.run, lease.material_set_snapshot_id) != "ready":
            raise ReportGenerationConflictError("资料或证据确认在生成期间已变化")
        sqlite_worker_queue.complete_worker_run(connection, worker)
        if _next_revision(connection, lease.report_id) != planned_revision.revision:
            raise ReportGenerationConflictError("报告 revision 序号已变化")
        new_seq = reports.compare_and_set_report_state(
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
                utc_timestamp(datetime.now(UTC)),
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
        reports.append_report_event(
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
        _append_event(connection, worker.run, "report_saved", "完整报告版本已保存。")
        if export_blocking_issues:
            _append_event(
                connection, worker.run, "export_blocked",
                f"报告内容已保存。请处理 {len(export_blocking_issues)} 项待完善事项后重新生成 Word。",
                action_required=True,
            )
        else:
            _append_event(connection, worker.run, "artifacts_ready", "Word 报告和审阅说明已准备完成。")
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
            JOIN reports r ON r.id = v.report_id AND r.status = 'active'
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
            JOIN reports r ON r.id = v.report_id AND r.status = 'active'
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


def _append_event(
    connection: sqlite3.Connection,
    run: WorkerRun,
    event_type: str,
    message: str,
    *,
    current_object: str | None = None,
    action_required: bool = False,
    payload: dict[str, object] | None = None,
) -> None:
    execute(
        connection,
        """
        INSERT INTO lightweight_report_generation_events (
            run_id, account_id, report_id, event_type, user_message, current_object, action_required, payload
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        run.id, run.account_id, run.report_id, event_type, message, current_object, action_required, payload or {},
    )


_RUN_PROJECTION = """
    SELECT w.id, w.account_id, w.report_id, w.status, w.started_at, w.failure_code,
           i.material_set_snapshot_id, i.base_report_state_seq, i.input_fingerprint,
           i.idempotency_key, i.model_id, i.expected_block_ids,
           v.report_state_seq AS result_report_state_seq, v.id AS result_revision_id, v.block_results
    FROM worker_runs AS w
    JOIN lightweight_report_generation_inputs AS i ON i.run_id = w.id
    LEFT JOIN lightweight_report_revisions AS v ON v.generation_run_id = w.id
"""


def _run_record(row: sqlite3.Row) -> ReportGenerationRunRecord:
    return ReportGenerationRunRecord(
        run_id=UUID(row["id"]),
        account_id=UUID(row["account_id"]),
        report_id=UUID(row["report_id"]),
        material_set_snapshot_id=UUID(row["material_set_snapshot_id"]),
        base_report_state_seq=row["base_report_state_seq"],
        input_fingerprint=row["input_fingerprint"],
        idempotency_key=UUID(row["idempotency_key"]),
        model_id=row["model_id"],
        status=row["status"],
        expected_block_ids=_BLOCK_IDS.validate_json(row["expected_block_ids"]),
        block_results=tuple(json.loads(row["block_results"])) if row["block_results"] else (),
        result_report_state_seq=row["result_report_state_seq"],
        result_revision_id=UUID(row["result_revision_id"]) if row["result_revision_id"] else None,
        failure_code=row["failure_code"],
        started_at=datetime.fromisoformat(row["started_at"]) if row["started_at"] else None,
    )


def _current_snapshot(connection: sqlite3.Connection, run: WorkerRun) -> sqlite3.Row | None:
    return fetch_one(
        connection,
        """
        SELECT snapshot.id, snapshot.snapshot_payload, snapshot.workspace_id,
               workspace.material_set_confirmed_fingerprint
        FROM material_set_snapshots snapshot JOIN material_workspaces workspace ON workspace.id = snapshot.workspace_id
        WHERE snapshot.report_id = ? AND snapshot.account_id = ?
        ORDER BY snapshot.created_at DESC, snapshot.id DESC LIMIT 1
        """,
        run.report_id, run.account_id,
    )


type SnapshotReadiness = Literal["ready", "waiting", "outdated", "unusable"]


def _snapshot_readiness(
    connection: sqlite3.Connection, run: WorkerRun, snapshot_id: UUID
) -> SnapshotReadiness:
    current = _current_snapshot(connection, run)
    if current is None or current["id"] != snapshot_id:
        return "outdated"
    snapshot = MaterialSetSnapshot.model_validate(current["snapshot_payload"])
    declarations = read_report_file_declarations(
        connection, account_id=run.account_id, workspace_id=current["workspace_id"],
    )
    confirmed = current["material_set_confirmed_fingerprint"]
    if (
        pending_file_description_count(declarations)
        or any(binding.status == "active" and source.status in {"uploading", "failed", "deleted"} for source, binding, _ in declarations)
        or (has_active_semantic_material(declarations) and confirmed != active_binding_fingerprint(declarations))
    ):
        return "outdated"
    for member in snapshot.members:
        matches = fetch_value(
            connection,
            """
            SELECT 1 FROM file_dossiers dossier
            JOIN file_agent_runs attempt ON attempt.id = dossier.run_id AND attempt.status = 'succeeded'
            JOIN report_material_bindings binding ON binding.id = dossier.binding_id
            JOIN current_file_declarations declaration ON declaration.binding_id = binding.id
            JOIN material_sources source ON source.id = binding.source_id AND source.id = dossier.source_id
            WHERE dossier.id = ? AND dossier.report_id = ? AND dossier.account_id = ?
              AND dossier.source_id = ? AND dossier.source_sha256 = ?
              AND dossier.declaration_revision = ? AND dossier.dossier_fingerprint = ?
              AND binding.id = ? AND binding.status = 'active' AND dossier.superseded_at IS NULL
              AND source.sha256 = dossier.source_sha256 AND source.status NOT IN ('failed', 'deleted')
              AND declaration.revision = dossier.declaration_revision
            """,
            member.dossier_id, run.report_id, run.account_id, member.source_id, member.source_sha256,
            member.declaration_revision, member.dossier_fingerprint, member.binding_id,
        )
        if matches is None:
            return "outdated"
    if fetch_value(
        connection,
        """SELECT 1 FROM worker_runs WHERE report_id = ? AND kind IN ('file_agent', 'image_agent')
           AND status IN ('queued', 'running') LIMIT 1""",
        run.report_id,
    ):
        return "waiting"
    statuses = {
        row["scope_id"]: row["status"]
        for row in fetch_all(
            connection,
            "SELECT scope_id, status FROM material_mapping_runs WHERE snapshot_id = ? ORDER BY created_at, id",
            snapshot_id,
        )
    }
    required = {statuses.get(scope.scope_id) for scope in snapshot.mapping_plan.scopes}
    if required & {"failed", "needs_attention", "superseded"}:
        return "unusable"
    return "ready" if required <= {"succeeded"} else "waiting"


async def enqueue_generation(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    account_id: UUID,
    report_id: UUID,
    material_set_snapshot_id: UUID,
    base_report_state_seq: int,
    input_fingerprint: str,
    idempotency_key: UUID,
    model_id: str,
    expected_block_ids: tuple[str, ...],
) -> ReportGenerationRunRecord:
    """Freeze the owned, confirmed snapshot and apply report-scoped request idempotency."""
    run = WorkerRun(run_id, "report_generation", account_id, report_id)
    inputs = ReportGenerationInputs(
        material_set_snapshot_id, base_report_state_seq, input_fingerprint, model_id,
        expected_block_ids, idempotency_key,
    )

    def write(connection: sqlite3.Connection) -> ReportGenerationRunRecord:
        _require_generation_access(connection, account_id, report_id)
        existing = fetch_one(
            connection, _RUN_PROJECTION + "WHERE w.report_id = ? AND w.account_id = ? AND i.idempotency_key = ?",
            report_id, account_id, idempotency_key,
        )
        if existing is not None:
            record = _run_record(existing)
            if inputs != ReportGenerationInputs(
                record.material_set_snapshot_id, record.base_report_state_seq, record.input_fingerprint,
                record.model_id, record.expected_block_ids, record.idempotency_key,
            ):
                raise ReportGenerationConflictError("幂等键已经用于其他报告生成输入")
            return record
        readiness = _snapshot_readiness(connection, run, material_set_snapshot_id)
        if readiness in {"outdated", "unusable"}:
            raise ReportGenerationConflictError("资料集合已变化或需处理，请刷新后重新生成")
        enqueue_frozen_report_generation(connection, run, inputs, max_attempts=2)
        _append_event(connection, run, "queued", "报告生成请求已接收，将使用当前输入和资料版本。")
        row = fetch_one(connection, _RUN_PROJECTION + "WHERE w.id = ?", run_id)
        return _run_record(row)

    return await database.write(write)


async def claim_generation(
    database: SQLiteDatabase, *, worker_id: str, lease_seconds: int = 900, report_id: UUID | None = None
) -> ReportGenerationLease | None:
    """Claim only current runs with all frozen evidence available, in a single writer transaction."""
    def write(connection: sqlite3.Connection) -> ReportGenerationLease | None:
        candidates = fetch_all(
            connection,
            _RUN_PROJECTION + """
            WHERE w.status = 'queued' AND (?1 IS NULL OR w.report_id = ?1)
            ORDER BY w.created_at, w.id
            """,
            report_id,
        )
        for row in candidates:
            record = _run_record(row)
            run = WorkerRun(record.run_id, "report_generation", record.account_id, record.report_id)
            try:
                _require_generation_access(connection, run.account_id, run.report_id)
                state = reports.read_lightweight_v4_state(connection, run.account_id, run.report_id)
                readiness = (
                    _snapshot_readiness(connection, run, record.material_set_snapshot_id)
                    if state.state_seq == record.base_report_state_seq else "outdated"
                )
            except (AccountEntitlementError, AccountNotFoundError, CapabilityDeniedError, ReportNotFoundError):
                readiness = "outdated"
            if readiness == "waiting":
                continue
            if readiness != "ready":
                sqlite_worker_queue.supersede_worker_run(connection, run.id)
                _append_event(
                    connection, run, "superseded", "报告输入或资料已变化，请处理后重新发起生成。",
                    action_required=True,
                )
                continue
            worker = sqlite_worker_queue.claim_worker_run(
                connection, run.id, worker_id=worker_id, lease_seconds=lease_seconds,
            )
            if worker is not None:
                _append_event(connection, run, "started", "系统已开始生成完整报告。")
                return bind_report_generation_lease(connection, worker)
        return None

    return await database.write(write)


async def append_block_event(
    database: SQLiteDatabase,
    *,
    lease: ReportGenerationLease,
    block_id: str,
    completed: bool,
    result: dict | None = None,
    display_label: str | None = None,
) -> None:
    """Record public progress while the worker still owns the frozen attempt."""
    def write(connection: sqlite3.Connection) -> None:
        worker = _active_attempt(connection, lease)
        if block_id not in lease.expected_block_ids:
            raise ReportGenerationPersistenceError("Progress refers to a block outside the frozen report")
        label = display_label or "报告内容"
        payload = {"blockId": block_id}
        if completed:
            payload["resultStatus"] = (result or {}).get("status")
        _append_event(
            connection, worker.run, "block_completed" if completed else "block_started",
            f"已完成：{label}" if completed else f"正在生成：{label}", current_object=label, payload=payload,
        )

    await database.write(write)


async def fail_generation(
    database: SQLiteDatabase,
    *,
    lease: ReportGenerationLease,
    failure_code: str,
    user_message: str,
    action_required: bool = False,
) -> None:
    """Record a failed attempt without changing the report or previous deliveries."""
    def write(connection: sqlite3.Connection) -> None:
        worker = _active_attempt(connection, lease)
        sqlite_worker_queue.settle_worker_run(connection, worker, outcome="failed", failure_code=failure_code[:100])
        _append_event(connection, worker.run, "failed", user_message, action_required=action_required)

    await database.write(write)


async def recover_worker_runs(database: SQLiteDatabase) -> None:
    """Recover abandoned work and append terminal report receipts in the same transaction."""
    def write(connection: sqlite3.Connection) -> None:
        for item in sqlite_worker_queue.recover_expired_worker_runs(connection):
            if item.run.kind == "report_generation" and item.failure_code:
                _append_event(
                    connection, item.run, "failed", "报告生成多次中断，请重新发起生成。",
                    action_required=True, payload={"failureCode": item.failure_code},
                )

    await database.write(write)


async def get_generation(
    database: SQLiteDatabase, *, account_id: UUID, report_id: UUID, run_id: UUID
) -> tuple[ReportGenerationRunRecord, tuple[sqlite3.Row, ...], tuple[sqlite3.Row, ...]]:
    """Read a public delivery snapshot, excluding internal audit artifacts."""
    def read(connection: sqlite3.Connection) -> tuple[ReportGenerationRunRecord, tuple[sqlite3.Row, ...], tuple[sqlite3.Row, ...]]:
        reports.read_report_summary(connection, account_id, report_id)
        row = fetch_one(
            connection, _RUN_PROJECTION + "WHERE w.id = ? AND w.report_id = ? AND w.account_id = ?",
            run_id, report_id, account_id,
        )
        if row is None:
            raise ReportGenerationPersistenceError("报告生成运行不存在")
        events = fetch_all(
            connection, "SELECT * FROM lightweight_report_generation_events WHERE run_id = ? ORDER BY id", run_id,
        )
        artifacts = fetch_all(
            connection,
            """
            SELECT a.id, a.kind, a.filename, a.media_type FROM lightweight_report_artifacts a
            JOIN lightweight_report_revisions v ON v.id = a.report_revision_id
            WHERE v.generation_run_id = ? AND a.kind IN ('word', 'review') ORDER BY a.kind
            """,
            run_id,
        )
        return _run_record(row), tuple(events), tuple(artifacts)

    return await database.read(read)


async def _latest_run(
    database: SQLiteDatabase, account_id: UUID, report_id: UUID, *, successful_only: bool
) -> ReportGenerationRunRecord | None:
    def read(connection: sqlite3.Connection) -> ReportGenerationRunRecord | None:
        reports.read_report_summary(connection, account_id, report_id)
        row = fetch_one(
            connection,
            _RUN_PROJECTION + """
            WHERE w.account_id = ? AND w.report_id = ? AND (? = 0 OR w.status = 'succeeded')
            ORDER BY w.created_at DESC, w.id DESC LIMIT 1
            """,
            account_id, report_id, successful_only,
        )
        return _run_record(row) if row is not None else None

    return await database.read(read)


async def latest_generation(
    database: SQLiteDatabase, *, account_id: UUID, report_id: UUID
) -> ReportGenerationRunRecord | None:
    """Read the most recent run for the active report."""
    return await _latest_run(database, account_id, report_id, successful_only=False)


async def latest_successful_generation(
    database: SQLiteDatabase, *, account_id: UUID, report_id: UUID
) -> ReportGenerationRunRecord | None:
    """Read the most recent committed revision for the active report."""
    return await _latest_run(database, account_id, report_id, successful_only=True)


async def list_internal_audit_artifacts(
    database: SQLiteDatabase,
) -> tuple[InternalAuditArtifactRecord, ...]:
    """List archived audit bundles for the operator permission checked by the caller."""
    def read(connection: sqlite3.Connection) -> tuple[InternalAuditArtifactRecord, ...]:
        rows = fetch_all(
            connection,
            """
            SELECT a.*, v.generation_run_id, v.report_id, v.created_at, r.title, w.account_id
            FROM lightweight_report_artifacts a JOIN lightweight_report_revisions v ON v.id = a.report_revision_id
            JOIN worker_runs w ON w.id = v.generation_run_id AND w.status = 'succeeded'
            JOIN reports r ON r.id = v.report_id
            WHERE a.kind = 'internal_audit' ORDER BY v.created_at DESC, a.id DESC
            """,
        )
        return tuple(
            InternalAuditArtifactRecord(
                artifact=ReportArtifactRecord(
                    UUID(row["id"]), UUID(row["report_revision_id"]), UUID(row["generation_run_id"]),
                    row["kind"], row["filename"], row["media_type"], row["content_fingerprint"], row["storage_ref"],
                ),
                account_id=UUID(row["account_id"]), report_id=UUID(row["report_id"]), report_title=row["title"],
                account_email="", created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        )

    return await database.read(read)


async def internal_audit_artifact_download_target(
    database: SQLiteDatabase, *, artifact_id: UUID
) -> InternalAuditArtifactRecord:
    """Resolve a named audit bundle after the caller checks internal authorization."""
    for item in await list_internal_audit_artifacts(database):
        if item.artifact.artifact_id == artifact_id:
            return item
    raise ReportGenerationPersistenceError("内部审计包不存在")
