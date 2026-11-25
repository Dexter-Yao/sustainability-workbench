# ABOUTME: 持久化单文件 Agent、资料快照和章节 Mapping 的可恢复运行与不可变 lineage。
# ABOUTME: 本模块不解释资料语义，也不承载人工确认事实。
# ABOUTME(en): Persists resumable runs and immutable lineage for per-file Agents, material snapshots and Mapping.
# ABOUTME(en): This module does not interpret material semantics, nor does it carry human confirmation facts.
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid5

import sqlite3
from pydantic import BaseModel, ConfigDict

from sustainability_desk.persistence import sqlite_worker_queue as queue

from sustainability_desk.persistence.sqlite_db import (
    SQLiteDatabase,
    fetch_value,
    fetch_one,
    fetch_all,
    execute,
    execute_many,
)

from sustainability_desk.material.intake.file_agent_contract import (
    FileDossier,
    FileAgentContext,
    FileAgentRunCheckpoint,
    FileAgentRunReceipt,
    FileAgentRunResult,
)
from sustainability_desk.material.intake.image_agent_contract import (
    ImageAgentContext,
    ImageAgentRunReceipt,
)
from sustainability_desk.material.intake.models import UserFileDeclarationRevision
from sustainability_desk.material.mapping.agent import MappingDossierEntry
from sustainability_desk.material.mapping.decisions import ValidatedMappingResult
from sustainability_desk.material.mapping.scope import MappingScopeDefinition
from sustainability_desk.material.mapping.snapshot import MaterialSetSnapshot

type ImageAgentRunStatus = Literal[
    "queued", "running", "succeeded", "failed", "superseded",
]

type PipelineRunStatus = Literal[
    "queued",
    "running",
    "succeeded",
    "needs_attention",
    "failed",
    "superseded",
]


class MaterialAgentPipelinePersistenceError(RuntimeError):
    """新资料 Agent 链路的持久化状态与调用合同不一致。"""


class MaterialAgentPipelineLeaseError(MaterialAgentPipelinePersistenceError):
    """运行租约不存在、已过期或已被其他 worker 接管。"""


class MappingRunInput(BaseModel):
    """章节 Mapping 的冻结输入，仅标识 File Agent 终态 Dossier 与已编译 scope。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scope: MappingScopeDefinition
    dossier_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class FileAgentRunRecord:
    """排队或终结后的 File Agent 运行记录。"""

    run_id: UUID
    account_id: UUID
    report_id: UUID
    workspace_id: UUID
    binding_id: UUID
    source_id: UUID
    declaration_revision_id: UUID
    input_fingerprint: str
    idempotency_key: str
    harness_version: str
    status: PipelineRunStatus
    attempt: int
    max_attempts: int
    context: FileAgentContext
    checkpoint: FileAgentRunCheckpoint | None
    dossier_id: UUID | None


@dataclass(frozen=True)
class FileAgentRunLease:
    """worker 对一次 File Agent 尝试的短期执行权。"""

    run_id: UUID
    lease_token: UUID
    attempt: int
    account_id: UUID
    report_id: UUID
    workspace_id: UUID
    binding_id: UUID
    input_fingerprint: str
    context: FileAgentContext
    checkpoint: FileAgentRunCheckpoint | None


@dataclass(frozen=True)
class ImageAgentRunRecord:
    """排队或终结后的 Image Agent 运行记录；表结构无 checkpoint/dossier_id。"""

    run_id: UUID
    account_id: UUID
    report_id: UUID
    workspace_id: UUID
    binding_id: UUID
    source_id: UUID
    declaration_revision_id: UUID
    input_fingerprint: str
    idempotency_key: str
    harness_version: str
    status: ImageAgentRunStatus
    attempt: int
    max_attempts: int
    context: ImageAgentContext
    updated_at: datetime


@dataclass(frozen=True)
class ImageAgentRunLease:
    """worker 对一次 Image Agent 尝试的短期执行权。"""

    run_id: UUID
    lease_token: UUID
    attempt: int
    account_id: UUID
    report_id: UUID
    workspace_id: UUID
    binding_id: UUID
    source_id: UUID
    input_fingerprint: str
    context: ImageAgentContext


@dataclass(frozen=True)
class MaterialSetSnapshotRecord:
    """数据库中的不可变资料集合快照。"""

    account_id: UUID
    workspace_id: UUID
    snapshot: MaterialSetSnapshot


@dataclass(frozen=True)
class CurrentDossierRecord:
    """当前 active Binding 对应的最新有效 Dossier 与用户声明。"""

    binding_id: UUID
    source_id: UUID
    object_path: str
    filename: str
    declaration: UserFileDeclarationRevision
    dossier: FileDossier

    def mapping_entry(self) -> MappingDossierEntry:
        """投影 Mapping Agent 的高信号 dossier 入口。"""

        return MappingDossierEntry(
            dossier=self.dossier,
            filename=self.filename,
            user_description=self.declaration.description,
        )


@dataclass(frozen=True)
class MaterialPipelineStatus:
    """准备中心所需的资料处理与资料映射运行摘要。"""

    file_queued_or_running: int
    mapping_queued_or_running: int
    file_needs_attention: int
    mapping_needs_attention: int
    file_failed: int
    mapping_failed: int
    # 排版素材的图片识别运行；与 File Agent 同属"文件仍在处理"，但不进 Mapping。
    image_queued_or_running: int = 0

    @property
    def queued_or_running(self) -> int:
        """保留聚合值给不区分阶段的内部诊断使用。"""

        return self.file_queued_or_running + self.mapping_queued_or_running

    @property
    def needs_attention(self) -> int:
        """保留聚合值给不区分阶段的内部诊断使用。"""

        return self.file_needs_attention + self.mapping_needs_attention

    @property
    def failed(self) -> int:
        """保留聚合值给不区分阶段的内部诊断使用。"""

        return self.file_failed + self.mapping_failed


@dataclass(frozen=True)
class CurrentFileAgentRun:
    """一个当前文件 binding 最近一次 File Agent 运行的受限投影。"""

    binding_id: UUID
    status: PipelineRunStatus
    dossier: FileDossier | None
    updated_at: datetime


@dataclass(frozen=True)
class MappingRunRecord:
    """章节 Mapping 的排队或终结记录。"""

    run_id: UUID
    account_id: UUID
    report_id: UUID
    workspace_id: UUID
    snapshot_id: UUID
    scope_id: str
    input_fingerprint: str
    idempotency_key: str
    mapping_policy_id: str
    harness_version: str
    status: PipelineRunStatus
    attempt: int
    max_attempts: int
    input: MappingRunInput


@dataclass(frozen=True)
class MappingRunLease:
    """worker 对一次章节 Mapping 尝试的短期执行权。"""

    run_id: UUID
    lease_token: UUID
    attempt: int
    account_id: UUID
    report_id: UUID
    workspace_id: UUID
    snapshot_id: UUID
    input_fingerprint: str
    input: MappingRunInput


@dataclass(frozen=True)
class MappingTraceRecord:
    """冻结资料快照中一次成功 Mapping 的观测定位，不复制模型正文。"""

    run_id: UUID
    scope_id: str
    input_fingerprint: str
    observation_run_id: str


def _file_run(row: sqlite3.Row) -> FileAgentRunRecord:
    checkpoint_payload = row["checkpoint"]
    return FileAgentRunRecord(
        run_id=row["id"],
        account_id=row["account_id"],
        report_id=row["report_id"],
        workspace_id=row["workspace_id"],
        binding_id=row["binding_id"],
        source_id=row["source_id"],
        declaration_revision_id=row["declaration_revision_id"],
        input_fingerprint=row["input_fingerprint"],
        idempotency_key=row["idempotency_key"],
        harness_version=row["harness_version"],
        status=row["status"],
        attempt=int(row["attempt"]),
        max_attempts=int(row["max_attempts"]),
        context=FileAgentContext.model_validate(row["input_payload"]),
        checkpoint=(
            FileAgentRunCheckpoint.model_validate(checkpoint_payload)
            if checkpoint_payload is not None
            else None
        ),
        dossier_id=row["dossier_id"],
    )


def _image_run(row: sqlite3.Row) -> ImageAgentRunRecord:
    return ImageAgentRunRecord(
        run_id=row["id"],
        account_id=row["account_id"],
        report_id=row["report_id"],
        workspace_id=row["workspace_id"],
        binding_id=row["binding_id"],
        source_id=row["source_id"],
        declaration_revision_id=row["declaration_revision_id"],
        input_fingerprint=row["input_fingerprint"],
        idempotency_key=row["idempotency_key"],
        harness_version=row["harness_version"],
        status=row["status"],
        attempt=int(row["attempt"]),
        max_attempts=int(row["max_attempts"]),
        context=ImageAgentContext.model_validate(row["input_payload"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _mapping_run(row: sqlite3.Row) -> MappingRunRecord:
    return MappingRunRecord(
        run_id=row["id"],
        account_id=row["account_id"],
        report_id=row["report_id"],
        workspace_id=row["workspace_id"],
        snapshot_id=row["snapshot_id"],
        scope_id=row["scope_id"],
        input_fingerprint=row["input_fingerprint"],
        idempotency_key=row["idempotency_key"],
        mapping_policy_id=row["mapping_policy_id"],
        harness_version=row["harness_version"],
        status=row["status"],
        attempt=int(row["attempt"]),
        max_attempts=int(row["max_attempts"]),
        input=MappingRunInput.model_validate(row["input_payload"]),
    )


_DETAIL_TABLES = {
    "file_agent": ("file_agent_run_details", "file_agent_runs"),
    "image_agent": ("image_agent_run_details", "image_agent_runs"),
    "mapping": ("mapping_run_details", "material_mapping_runs"),
}


def _matching_run(
    connection: sqlite3.Connection,
    kind: queue.MaterialRunKind,
    report_id: UUID,
    idempotency_key: str,
) -> sqlite3.Row | None:
    view = _DETAIL_TABLES[kind][1]
    return fetch_one(
        connection,
        f"SELECT * FROM {view} WHERE report_id = ? AND idempotency_key = ?",
        report_id,
        idempotency_key,
    )


def _run_details(connection: sqlite3.Connection, run: queue.WorkerRun) -> sqlite3.Row:
    view = _DETAIL_TABLES[run.kind][1]
    row = fetch_one(connection, f"SELECT * FROM {view} WHERE id = ?", run.id)
    if row is None:
        raise MaterialAgentPipelinePersistenceError("Missing material run details")
    return row


def _claim_material_run(
    connection: sqlite3.Connection,
    kind: queue.MaterialRunKind,
    *,
    worker_id: str,
    lease_seconds: int,
    report_id: UUID | None,
    scope_id: str | None = None,
) -> queue.WorkerLease | None:
    run_id = queue.next_material_run(connection, kind=kind, report_id=report_id, scope_id=scope_id)
    if run_id is None:
        return None
    return queue.claim_worker_run(connection, run_id, worker_id=worker_id, lease_seconds=lease_seconds)


def _active_attempt(
    connection: sqlite3.Connection, kind: queue.MaterialRunKind, run_id: UUID, token: UUID
) -> queue.WorkerLease:
    try:
        return queue.active_worker_lease(connection, run_id, token, kind)
    except queue.WorkerLeaseLostError as error:
        raise MaterialAgentPipelineLeaseError(str(run_id)) from error


def _source_revision_is_current(connection: sqlite3.Connection, run: sqlite3.Row) -> bool:
    return fetch_value(
        connection,
        """
        SELECT 1 FROM report_material_bindings binding
        JOIN current_file_declarations declaration ON declaration.binding_id = binding.id
        JOIN material_sources source ON source.id = binding.source_id
        JOIN reports report ON report.id = ?
        WHERE binding.id = ? AND binding.status = 'active' AND report.status = 'active'
          AND declaration.id = ? AND source.id = ? AND source.status NOT IN ('failed', 'deleted')
        """,
        run["report_id"], run["binding_id"], run["declaration_revision_id"], run["source_id"],
    ) is not None


async def enqueue_file_agent_run(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    account_id: UUID,
    report_id: UUID,
    workspace_id: UUID,
    binding_id: UUID,
    declaration_revision_id: UUID,
    context: FileAgentContext,
    input_fingerprint: str,
    idempotency_key: str,
    harness_version: str,
    max_attempts: int = 3,
) -> FileAgentRunRecord:
    """幂等创建一项 File Agent 运行；相同业务输入返回原运行。"""

    def operation(connection: sqlite3.Connection) -> FileAgentRunRecord:
        existing = _matching_run(connection, "file_agent", report_id, idempotency_key)
        if existing is not None:
            return _file_run(existing)
        run = queue.WorkerRun(run_id, "file_agent", account_id, report_id)
        queue.enqueue_worker_run(connection, run, max_attempts=max_attempts)
        execute(
            connection,
            """
            INSERT INTO file_agent_run_details (
                id, account_id, report_id, workspace_id, binding_id, source_id,
                declaration_revision_id, input_fingerprint, idempotency_key, harness_version, input_payload
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            run_id, account_id, report_id, workspace_id, binding_id, context.source_revision.source_id,
            declaration_revision_id, input_fingerprint, idempotency_key, harness_version,
            context.model_dump(mode="json"),
        )
        return _file_run(_run_details(connection, run))

    return await database.write(operation)


async def claim_file_agent_run(
    database: SQLiteDatabase,
    *,
    worker_id: str,
    lease_seconds: int = 300,
    report_id: UUID | None = None,
) -> FileAgentRunLease | None:
    """Claim a queued file under the common worker lease."""

    def operation(connection: sqlite3.Connection) -> FileAgentRunLease | None:
        lease = _claim_material_run(
            connection, "file_agent", worker_id=worker_id, lease_seconds=lease_seconds, report_id=report_id
        )
        if lease is None:
            return None
        record = _file_run(_run_details(connection, lease.run))
        return FileAgentRunLease(
            run_id=record.run_id, lease_token=lease.token, attempt=lease.attempt,
            account_id=record.account_id, report_id=record.report_id,
            workspace_id=record.workspace_id, binding_id=record.binding_id,
            input_fingerprint=record.input_fingerprint, context=record.context,
            checkpoint=record.checkpoint,
        )

    return await database.write(operation)


async def finish_file_agent_run(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    lease_token: UUID,
    result: FileAgentRunResult,
    retryable_failure: bool = False,
) -> None:
    """持有效租约原子写入 FileDossier、恢复点和运行终态。

    retryable_failure 只对 failed 结果生效：attempt 仍有余量时回置 queued 等待
    重新 claim，并保留本次 failure_code 与 receipt 作为失败痕迹（下次终结覆盖）；
    attempt 用尽或不可重试错误才落终态 failed。
    """

    if result.receipt.run_id != run_id:
        raise ValueError("File Agent receipt belongs to a different run")
    if retryable_failure and result.status != "failed":
        raise ValueError("retryable_failure requires a failed result")
    terminal_status: queue.WorkerOutcome = {
        "completed": "succeeded", "suspended": "needs_attention", "failed": "failed",
    }[result.status]

    def operation(connection: sqlite3.Connection) -> None:
        lease = _active_attempt(connection, "file_agent", run_id, lease_token)
        run = _run_details(connection, lease.run)
        if not _source_revision_is_current(connection, run):
            queue.supersede_worker_run(connection, run_id)
            return
        if int(run["attempt"]) != result.receipt.attempt:
            raise MaterialAgentPipelinePersistenceError(
                "File Agent receipt attempt 与数据库运行不一致"
            )
        frozen_context = FileAgentContext.model_validate(run["input_payload"])

        dossier_id: UUID | None = None
        if result.dossier is not None:
            dossier = result.dossier
            if (
                dossier.source_revision != frozen_context.source_revision
                or dossier.source_revision
                != result.receipt.source_revision
            ):
                raise MaterialAgentPipelinePersistenceError(
                    "FileDossier 来源版本与运行输入不一致"
                )
            execute(connection,
                """
                update file_dossiers
                set superseded_at = utc_now()
                where binding_id = ?1 and superseded_at is null
                """,
                run["binding_id"],
            )
            execute(connection,
                """
                insert into file_dossiers (
                  id, run_id, account_id, report_id, workspace_id, binding_id,
                  source_id, source_sha256, declaration_revision,
                  dossier_fingerprint, dossier_payload
                ) values (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)
                """,
                dossier.dossier_id,
                run_id,
                run["account_id"],
                run["report_id"],
                run["workspace_id"],
                run["binding_id"],
                dossier.source_revision.source_id,
                dossier.source_revision.source_sha256,
                dossier.source_revision.declaration_revision,
                dossier.dossier_fingerprint,
                dossier.model_dump(mode="json"),
            )
            dossier_id = dossier.dossier_id

        new_status = queue.settle_worker_run(
            connection, lease, outcome=terminal_status, failure_code=result.receipt.failure_code,
            retryable=retryable_failure,
        )
        checkpoint = result.checkpoint.model_dump(mode="json") if result.checkpoint else None
        execute(
            connection,
            """
            UPDATE file_agent_run_details SET output_payload = ?, checkpoint = ?, receipt = ?, dossier_id = ?
            WHERE id = ?
            """,
            result.model_dump(mode="json"),
            run["checkpoint"] if new_status == "queued" and checkpoint is None else checkpoint,
            result.receipt.model_dump(mode="json"), dossier_id, run_id,
        )

    await database.write(operation)


async def requeue_file_agent_run(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    expected_input_fingerprint: str,
) -> None:
    """在外部条件已补齐后恢复 needs_attention 节点，保留原 checkpoint。"""

    def operation(connection: sqlite3.Connection) -> None:
        changed = execute(
            connection,
            """
            UPDATE worker_runs SET status = 'queued', finished_at = NULL, failure_code = NULL,
                updated_at = utc_now()
            WHERE id = ?1 AND kind = 'file_agent' AND status = 'needs_attention' AND attempt < max_attempts
              AND EXISTS (SELECT 1 FROM file_agent_run_details WHERE id = ?1 AND input_fingerprint = ?2)
            """,
            run_id, expected_input_fingerprint,
        )
        if changed.rowcount != 1:
            raise MaterialAgentPipelinePersistenceError("File Agent 运行不可恢复或输入已变化")

    await database.write(operation)


async def supersede_file_agent_runs(
    database: SQLiteDatabase,
    *,
    report_id: UUID,
    binding_id: UUID,
    except_input_fingerprint: str,
) -> None:
    """声明或来源变化时使旧运行失效；旧 dossier 与收据继续保留。"""

    def operation(connection: sqlite3.Connection) -> None:
        for row in fetch_all(
            connection,
            """
            SELECT id FROM file_agent_runs
            WHERE report_id = ? AND binding_id = ? AND input_fingerprint <> ?
            """,
            report_id, binding_id, except_input_fingerprint,
        ):
            queue.supersede_worker_run(connection, row["id"])

    await database.write(operation)


async def enqueue_image_agent_run(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    account_id: UUID,
    report_id: UUID,
    workspace_id: UUID,
    binding_id: UUID,
    declaration_revision_id: UUID,
    context: ImageAgentContext,
    input_fingerprint: str,
    idempotency_key: str,
    harness_version: str,
    max_attempts: int = 3,
) -> ImageAgentRunRecord:
    """幂等创建一项 Image Agent 运行；相同业务输入返回原运行。"""

    def operation(connection: sqlite3.Connection) -> ImageAgentRunRecord:
        existing = _matching_run(connection, "image_agent", report_id, idempotency_key)
        if existing is not None:
            return _image_run(existing)
        run = queue.WorkerRun(run_id, "image_agent", account_id, report_id)
        queue.enqueue_worker_run(connection, run, max_attempts=max_attempts)
        execute(
            connection,
            """
            INSERT INTO image_agent_run_details (
                id, account_id, report_id, workspace_id, binding_id, source_id,
                declaration_revision_id, input_fingerprint, idempotency_key, harness_version, input_payload
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            run_id, account_id, report_id, workspace_id, binding_id, context.source_revision.source_id,
            declaration_revision_id, input_fingerprint, idempotency_key, harness_version,
            context.model_dump(mode="json"),
        )
        return _image_run(_run_details(connection, run))

    return await database.write(operation)


async def claim_image_agent_run(
    database: SQLiteDatabase,
    *,
    worker_id: str,
    lease_seconds: int = 300,
    report_id: UUID | None = None,
) -> ImageAgentRunLease | None:
    """Claim a queued image under the common worker lease."""

    def operation(connection: sqlite3.Connection) -> ImageAgentRunLease | None:
        lease = _claim_material_run(
            connection, "image_agent", worker_id=worker_id, lease_seconds=lease_seconds, report_id=report_id
        )
        if lease is None:
            return None
        record = _image_run(_run_details(connection, lease.run))
        return ImageAgentRunLease(
            run_id=record.run_id, lease_token=lease.token, attempt=lease.attempt,
            account_id=record.account_id, report_id=record.report_id,
            workspace_id=record.workspace_id, binding_id=record.binding_id,
            input_fingerprint=record.input_fingerprint, context=record.context,
            source_id=record.source_id,
        )

    return await database.write(operation)


def settle_image_agent_attempt(
    connection: sqlite3.Connection,
    *,
    run_id: UUID,
    lease_token: UUID,
    status: Literal["succeeded", "failed"],
    output_payload: dict | None,
    receipt: ImageAgentRunReceipt,
    retryable_failure: bool = False,
) -> bool:
    """Persist an image outcome in the caller's write, returning whether the source is current."""
    if status == "succeeded" and (output_payload is None or retryable_failure):
        raise ValueError("A successful image run requires its result and cannot be retried")
    lease = _active_attempt(connection, "image_agent", run_id, lease_token)
    if receipt.run_id != run_id or receipt.attempt != lease.attempt:
        raise MaterialAgentPipelinePersistenceError("Image Agent receipt belongs to a different attempt")
    run = _run_details(connection, lease.run)
    if not _source_revision_is_current(connection, run):
        queue.supersede_worker_run(connection, run_id)
        return False
    queue.settle_worker_run(
        connection, lease, outcome=status, failure_code=receipt.failure_code, retryable=retryable_failure,
    )
    execute(
        connection,
        "UPDATE image_agent_run_details SET output_payload = ?, receipt = ? WHERE id = ?",
        output_payload, receipt.model_dump(mode="json"), run_id,
    )
    return True


async def finish_image_agent_run(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    lease_token: UUID,
    status: Literal["succeeded", "failed"],
    output_payload: dict | None,
    receipt: ImageAgentRunReceipt,
    retryable_failure: bool = False,
) -> None:
    """Record an image attempt without applying an asset side effect."""
    await database.write(lambda connection: settle_image_agent_attempt(
        connection, run_id=run_id, lease_token=lease_token, status=status,
        output_payload=output_payload, receipt=receipt, retryable_failure=retryable_failure,
    ))


async def supersede_image_agent_runs(
    database: SQLiteDatabase,
    *,
    report_id: UUID,
    binding_id: UUID,
    except_input_fingerprint: str,
) -> None:
    """声明或来源变化时使旧 Image Agent 运行失效；已提升的 evidence_assets 继续保留。"""

    def operation(connection: sqlite3.Connection) -> None:
        for row in fetch_all(
            connection,
            """
            SELECT id FROM image_agent_runs
            WHERE report_id = ? AND binding_id = ? AND input_fingerprint <> ?
            """,
            report_id, binding_id, except_input_fingerprint,
        ):
            queue.supersede_worker_run(connection, row["id"])

    await database.write(operation)


async def unfinished_image_agent_run_count(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> int:
    """统计当前活跃排版素材 binding 中尚未完成的 Image Agent 运行；只计 queued/running。"""

    def operation(connection: sqlite3.Connection) -> int:

        count = fetch_value(connection,
            """
            select count(*)
            from (
              select binding.id, current_run.status
              from report_material_bindings binding
              join material_workspaces workspace on workspace.id = binding.workspace_id
              join material_sources source
                on source.id = binding.source_id and source.workspace_id = binding.workspace_id
              join current_file_declarations declaration on declaration.binding_id = binding.id
              left join image_agent_runs current_run on current_run.id = (
                select run.id from image_agent_runs run
                where run.binding_id = binding.id
                  and run.report_id = ?1 and run.account_id = ?2
                order by run.created_at desc, run.id desc
                limit 1
              )
              where workspace.report_id = ?1 and workspace.account_id = ?2
                and binding.status = 'active'
                and source.status not in ('failed', 'deleted')
                and declaration.role = 'layout_asset'
            ) current
            where current.status in ('queued', 'running')
            """,
            report_id,
            account_id,
        )
        return int(count or 0)

    return await database.read(operation)


async def never_enqueued_image_agent_binding_ids(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> tuple[UUID, ...]:
    """找出说明已填却没有有效 Image Agent 运行的当前活跃排版素材 binding。

    说明为空的素材尚不具备入队条件，不算遗漏；superseded 表示当前没有有效 run，
    与从未入队同处境——都靠补入队恢复。
    """

    def operation(connection: sqlite3.Connection) -> tuple[UUID, ...]:

        rows = fetch_all(connection,
            """
            select current.id as binding_id
            from (
              select binding.id, current_run.status
              from report_material_bindings binding
              join material_workspaces workspace on workspace.id = binding.workspace_id
              join material_sources source
                on source.id = binding.source_id and source.workspace_id = binding.workspace_id
              join current_file_declarations declaration on declaration.binding_id = binding.id
              left join image_agent_runs current_run on current_run.id = (
                select run.id from image_agent_runs run
                where run.binding_id = binding.id
                  and run.report_id = ?1 and run.account_id = ?2
                order by run.created_at desc, run.id desc
                limit 1
              )
              where workspace.report_id = ?1 and workspace.account_id = ?2
                and binding.status = 'active'
                and source.status not in ('failed', 'deleted')
                and declaration.role = 'layout_asset'
                and trim(declaration.description) <> ''
            ) current
            where current.status is null or current.status = 'superseded'
            """,
            report_id,
            account_id,
        )
        return tuple(row["binding_id"] for row in rows)

    return await database.read(operation)


async def list_current_image_agent_runs(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> tuple[ImageAgentRunRecord, ...]:
    """读取每个当前活跃排版素材 binding 的最新非 superseded Image Agent 运行，供准备中心投影。"""

    def operation(connection: sqlite3.Connection) -> tuple[ImageAgentRunRecord, ...]:

        rows = fetch_all(connection,
            """
            select run.*
            from image_agent_runs run
            join report_material_bindings binding on binding.id = run.binding_id
            join material_workspaces workspace on workspace.id = run.workspace_id
            where run.account_id = ?1 and run.report_id = ?2
              and workspace.account_id = ?1 and workspace.report_id = ?2
              and binding.status = 'active'
              and run.status <> 'superseded'
              and run.id = (
                select latest.id from image_agent_runs latest
                where latest.binding_id = run.binding_id and latest.status <> 'superseded'
                order by latest.created_at desc, latest.id desc limit 1
              )
            order by run.binding_id
            """,
            account_id,
            report_id,
        )
        return tuple(_image_run(row) for row in rows)

    return await database.read(operation)


async def load_image_agent_receipts(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> tuple[ImageAgentRunReceipt, ...]:
    """读取每个当前活跃排版素材 binding 最新成功运行的收据，供内部审计包复盘。"""

    def operation(connection: sqlite3.Connection) -> tuple[ImageAgentRunReceipt, ...]:

        rows = fetch_all(connection,
            """
            select run.receipt
            from image_agent_runs run
            join report_material_bindings binding on binding.id = run.binding_id
            join material_workspaces workspace on workspace.id = run.workspace_id
            where run.account_id = ?1 and run.report_id = ?2
              and workspace.account_id = ?1 and workspace.report_id = ?2
              and binding.status = 'active'
              and run.status = 'succeeded'
              and run.id = (
                select latest.id from image_agent_runs latest
                where latest.binding_id = run.binding_id and latest.status = 'succeeded'
                order by latest.created_at desc, latest.id desc limit 1
              )
            order by run.binding_id
            """,
            account_id,
            report_id,
        )
        if any(row["receipt"] is None for row in rows):
            raise MaterialAgentPipelinePersistenceError(
                "成功的 Image Agent 运行缺少收据"
            )
        return tuple(
            ImageAgentRunReceipt.model_validate(row["receipt"]) for row in rows
        )

    return await database.read(operation)


async def store_material_set_snapshot(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    workspace_id: UUID,
    snapshot: MaterialSetSnapshot,
) -> MaterialSetSnapshotRecord:
    """按输入指纹幂等保存不可变资料集合。

    同指纹重建时快照身份与 payload 不变，但刷新 created_at 列——该列的语义是
    「最近一次由同步流程确认/重建的时间」，latest_material_set_snapshot 据此定位
    当前资料集；否则用户改回旧资料组合后，「最新快照」会错误指向已被替换的集合。
    """

    def operation(connection: sqlite3.Connection) -> MaterialSetSnapshotRecord:

        row = fetch_one(connection,
            """
            insert into material_set_snapshots (
              id, account_id, report_id, workspace_id, input_fingerprint,
              snapshot_payload, created_at
            ) values (?1, ?2, ?3, ?4, ?5, ?6, ?7)
            on conflict (report_id, input_fingerprint) do update
            set created_at = excluded.created_at
            returning *
            """,
            snapshot.snapshot_id,
            account_id,
            snapshot.report_id,
            workspace_id,
            snapshot.input_fingerprint,
            snapshot.model_dump(mode="json"),
            snapshot.created_at,
        )
        if row is None:
            raise MaterialAgentPipelinePersistenceError("资料集合快照写入后无法读取")
        return MaterialSetSnapshotRecord(
            account_id=row["account_id"],
            workspace_id=row["workspace_id"],
            snapshot=MaterialSetSnapshot.model_validate(row["snapshot_payload"]),
        )

    return await database.write(operation)


async def enqueue_mapping_run(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    account_id: UUID,
    report_id: UUID,
    workspace_id: UUID,
    snapshot_id: UUID,
    scope: MappingScopeDefinition,
    dossier_ids: tuple[UUID, ...],
    input_fingerprint: str,
    idempotency_key: str,
    mapping_policy_id: str,
    harness_version: str,
    max_attempts: int = 3,
) -> MappingRunRecord:
    """幂等创建一个章节 Mapping 运行，不把 dossier 正文复制进输入。"""

    def operation(connection: sqlite3.Connection) -> MappingRunRecord:
        existing = _matching_run(connection, "mapping", report_id, idempotency_key)
        if existing is not None:
            if existing["status"] == "failed" and existing["attempt"] < existing["max_attempts"]:
                execute(
                    connection,
                    """UPDATE worker_runs SET status = 'queued', finished_at = NULL, updated_at = utc_now()
                       WHERE id = ?""",
                    existing["id"],
                )
                execute(connection, "UPDATE mapping_run_details SET receipt = NULL WHERE id = ?", existing["id"])
                existing = fetch_one(connection, "SELECT * FROM material_mapping_runs WHERE id = ?", existing["id"])
            return _mapping_run(existing)
        mapping_input = MappingRunInput(scope=scope, dossier_ids=dossier_ids)
        run = queue.WorkerRun(run_id, "mapping", account_id, report_id, scope.scope_id)
        queue.enqueue_worker_run(connection, run, max_attempts=max_attempts)
        execute(
            connection,
            """
            INSERT INTO mapping_run_details (
                id, account_id, report_id, workspace_id, snapshot_id, scope_id, input_fingerprint,
                idempotency_key, mapping_policy_id, harness_version, input_payload
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            run_id, account_id, report_id, workspace_id, snapshot_id, scope.scope_id, input_fingerprint,
            idempotency_key, mapping_policy_id, harness_version, mapping_input.model_dump(mode="json"),
        )
        return _mapping_run(_run_details(connection, run))

    return await database.write(operation)


async def claim_mapping_run(
    database: SQLiteDatabase,
    *,
    worker_id: str,
    lease_seconds: int = 960,
    report_id: UUID | None = None,
    scope_id: str | None = None,
) -> MappingRunLease | None:
    """Claim a queued mapping under the common worker lease."""

    def operation(connection: sqlite3.Connection) -> MappingRunLease | None:
        lease = _claim_material_run(
            connection, "mapping", worker_id=worker_id, lease_seconds=lease_seconds,
            report_id=report_id, scope_id=scope_id,
        )
        if lease is None:
            return None
        record = _mapping_run(_run_details(connection, lease.run))
        return MappingRunLease(
            run_id=record.run_id, lease_token=lease.token, attempt=lease.attempt,
            account_id=record.account_id, report_id=record.report_id, workspace_id=record.workspace_id,
            snapshot_id=record.snapshot_id, input_fingerprint=record.input_fingerprint, input=record.input,
        )

    return await database.write(operation)


async def finish_mapping_run(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    lease_token: UUID,
    result: ValidatedMappingResult,
    receipt: dict[str, object],
) -> None:
    """持有效租约写入 Block 对 FileMaterial 的采用决定。"""

    def operation(connection: sqlite3.Connection) -> None:
        lease = _active_attempt(connection, "mapping", run_id, lease_token)
        run = _run_details(connection, lease.run)
        if result.scope_id != run["scope_id"]:
            raise MaterialAgentPipelinePersistenceError(
                "Mapping 结果不属于当前章节 scope"
            )
        snapshot_row = fetch_one(
            connection, "SELECT snapshot_payload FROM material_set_snapshots WHERE id = ?", run["snapshot_id"],
        )
        snapshot = MaterialSetSnapshot.model_validate(snapshot_row["snapshot_payload"])
        snapshot_dossier_ids = {member.dossier_id for member in snapshot.members}

        planned_dossier_ids = set(snapshot.mapping_plan.candidate_dossier_ids)
        if not planned_dossier_ids.issubset(snapshot_dossier_ids):
            raise MaterialAgentPipelinePersistenceError("冻结 Mapping plan 引用了快照外资料")
        decision_material_rows: list[tuple[object, ...]] = []
        for decision in result.block_decisions:
            decision_id = uuid5(run_id, f"block-decision:{decision.block_id}")
            execute(connection,
                """
                insert into block_material_decisions (
                  id, mapping_run_id, account_id, report_id, snapshot_id,
                  scope_id, block_id, disposition, material_ids,
                  reason, decision_payload
                ) values (
                  ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11
                )
                """,
                decision_id,
                run_id,
                run["account_id"],
                run["report_id"],
                run["snapshot_id"],
                run["scope_id"],
                decision.block_id,
                decision.disposition,
                list(decision.material_ids),
                decision.reason,
                decision.model_dump(mode="json"),
            )
            decision_material_rows.extend(
                (
                    decision_id,
                    material_id,
                    ordinal,
                )
                for ordinal, material_id in enumerate(
                    decision.material_ids,
                    start=1,
                )
            )
        if decision_material_rows:
            execute_many(connection,
                """
                insert into block_material_decision_materials (
                  decision_id, material_id, ordinal
                ) values (?1, ?2, ?3)
                """,
                decision_material_rows,
            )
        queue.settle_worker_run(connection, lease, outcome="succeeded")
        execute(
            connection, "UPDATE mapping_run_details SET result_payload = ?, receipt = ? WHERE id = ?",
            result.model_dump(mode="json"), receipt, run_id,
        )

    await database.write(operation)


async def fail_mapping_run(
    database: SQLiteDatabase,
    *,
    run_id: UUID,
    lease_token: UUID,
    failure_code: str,
    receipt: dict[str, object],
    needs_attention: bool = False,
    retryable_failure: bool = False,
) -> None:
    """Finish a failed or suspended Mapping attempt under its current lease."""
    if needs_attention and retryable_failure:
        raise ValueError("needs_attention must wait for a user action")

    def operation(connection: sqlite3.Connection) -> None:
        lease = _active_attempt(connection, "mapping", run_id, lease_token)
        queue.settle_worker_run(
            connection, lease, outcome="needs_attention" if needs_attention else "failed",
            failure_code=failure_code, retryable=retryable_failure,
        )
        execute(connection, "UPDATE mapping_run_details SET receipt = ? WHERE id = ?", receipt, run_id)

    await database.write(operation)


async def list_current_dossiers(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> tuple[CurrentDossierRecord, ...]:
    """读取当前 active 语义资料的最新 dossier；排版素材和旧 lineage 不进入 snapshot。"""

    def operation(connection: sqlite3.Connection) -> tuple[CurrentDossierRecord, ...]:

        rows = fetch_all(connection,
            """
            select binding.id as binding_id, source.id as source_id,
                   source.object_path, source.original_filename as filename,
                   revision.id as declaration_revision_id, revision.revision,
                   revision.description, revision.role, revision.topic_tags,
                   revision.asset_title, revision.created_at as declared_at,
                   dossier.dossier_payload
            from report_material_bindings binding
            join material_workspaces workspace on workspace.id = binding.workspace_id
            join material_sources source on source.id = binding.source_id
            join current_file_declarations revision on revision.binding_id = binding.id
            join file_dossiers dossier
              on dossier.binding_id = binding.id and dossier.superseded_at is null
            where workspace.report_id = ?1 and workspace.account_id = ?2
              and binding.status = 'active'
              and source.status <> 'failed'
              and revision.role = 'semantic_material'
            order by binding.created_at, binding.id
            """,
            report_id,
            account_id,
        )
        return tuple(
            CurrentDossierRecord(
                binding_id=row["binding_id"],
                source_id=row["source_id"],
                object_path=row["object_path"],
                filename=row["filename"],
                declaration=UserFileDeclarationRevision(
                    revision_id=row["declaration_revision_id"],
                    binding_id=row["binding_id"],
                    revision=row["revision"],
                    description=row["description"],
                    role=row["role"],
                    topic_tags=list(row["topic_tags"]),
                    asset_title=row["asset_title"],
                    declared_at=row["declared_at"],
                ),
                dossier=FileDossier.model_validate(row["dossier_payload"]),
            )
            for row in rows
        )

    return await database.read(operation)


async def list_current_file_agent_runs(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> tuple[CurrentFileAgentRun, ...]:
    """读取每个当前文件 binding 的最近 File Agent 状态，不泄漏运行收据。"""

    def operation(connection: sqlite3.Connection) -> tuple[CurrentFileAgentRun, ...]:

        rows = fetch_all(connection,
            """
            select
                   run.binding_id, run.status, run.updated_at, dossier.dossier_payload
            from file_agent_runs run
            join report_material_bindings binding on binding.id = run.binding_id
            join material_workspaces workspace on workspace.id = run.workspace_id
            left join file_dossiers dossier
              on dossier.id = run.dossier_id and dossier.superseded_at is null
            where run.account_id = ?1 and run.report_id = ?2
              and workspace.account_id = ?1 and workspace.report_id = ?2
              and run.id = (
                select latest.id from file_agent_runs latest
                where latest.binding_id = run.binding_id
                order by latest.created_at desc, latest.id desc limit 1
              )
            order by run.binding_id
            """,
            account_id,
            report_id,
        )
        return tuple(
            CurrentFileAgentRun(
                binding_id=row["binding_id"],
                status=row["status"],
                dossier=(
                    FileDossier.model_validate(row["dossier_payload"])
                    if row["dossier_payload"] is not None
                    else None
                ),
                updated_at=datetime.fromisoformat(row["updated_at"]),
            )
            for row in rows
        )

    return await database.read(operation)


async def load_dossiers(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
    dossier_ids: tuple[UUID, ...],
) -> tuple[CurrentDossierRecord, ...]:
    """按冻结身份读取 dossier 及其当时声明；允许来源后来被移出报告。"""

    def operation(connection: sqlite3.Connection) -> tuple[CurrentDossierRecord, ...]:

        if not dossier_ids:
            return ()
        rows = fetch_all(connection,
            """
            select dossier.id as dossier_id, dossier.binding_id, dossier.source_id,
                   source.object_path, source.original_filename as filename,
                   revision.id as declaration_revision_id, revision.revision,
                   revision.description, revision.role, revision.topic_tags,
                   revision.asset_title, revision.created_at as declared_at,
                   dossier.dossier_payload
            from file_dossiers dossier
            join material_sources source on source.id = dossier.source_id
            join material_workspaces workspace on workspace.id = dossier.workspace_id
            join user_file_declaration_revisions revision
              on revision.binding_id = dossier.binding_id
             and revision.revision = dossier.declaration_revision
            where dossier.id in (select value from json_each(?1))
              and dossier.report_id = ?2 and dossier.account_id = ?3
              and workspace.report_id = ?2
            order by (select key from json_each(?1) where value = dossier.id)
            """,
            list(dossier_ids),
            report_id,
            account_id,
        )
        if len(rows) != len(dossier_ids):
            raise MaterialAgentPipelinePersistenceError(
                "Mapping 冻结输入引用的 dossier 不完整"
            )
        return tuple(
            CurrentDossierRecord(
                binding_id=row["binding_id"],
                source_id=row["source_id"],
                object_path=row["object_path"],
                filename=row["filename"],
                declaration=UserFileDeclarationRevision(
                    revision_id=row["declaration_revision_id"],
                    binding_id=row["binding_id"],
                    revision=row["revision"],
                    description=row["description"],
                    role=row["role"],
                    topic_tags=list(row["topic_tags"]),
                    asset_title=row["asset_title"],
                    declared_at=row["declared_at"],
                ),
                dossier=FileDossier.model_validate(row["dossier_payload"]),
            )
            for row in rows
        )

    return await database.read(operation)


class UnfinishedFileAgentWork(BaseModel):
    """尚未形成 Mapping 输入的语义资料，按处境分类。

    三者需要完全不同的处置：never_enqueued 是产品自身遗漏（可补入队自愈）；
    in_flight 只需等待；failed 需要用户重传或移出。合并成一个计数会让用户
    面对"请处理失败或仍在处理的资料"却无从判断该做什么。
    """

    model_config = ConfigDict(frozen=True)

    never_enqueued_binding_ids: tuple[UUID, ...] = ()
    in_flight_count: int = 0
    failed_count: int = 0

    @property
    def total(self) -> int:
        return (
            len(self.never_enqueued_binding_ids)
            + self.in_flight_count
            + self.failed_count
        )


async def unfinished_file_agent_work(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> UnfinishedFileAgentWork:
    """读取尚未形成可进入 Mapping 的当前活跃语义文件分析，并区分其处境。"""

    def operation(connection: sqlite3.Connection) -> UnfinishedFileAgentWork:

        rows = fetch_all(connection,
            """
            select current.id as binding_id, current.status
            from (
              select binding.id, current_run.status
              from report_material_bindings binding
              join material_workspaces workspace on workspace.id = binding.workspace_id
              join material_sources source
                on source.id = binding.source_id and source.workspace_id = binding.workspace_id
              join current_file_declarations declaration on declaration.binding_id = binding.id
              left join file_agent_runs current_run on current_run.id = (
                select run.id from file_agent_runs run
                where run.binding_id = binding.id
                  and run.report_id = ?1 and run.account_id = ?2
                order by run.created_at desc, run.id desc
                limit 1
              )
              where workspace.report_id = ?1 and workspace.account_id = ?2
                and binding.status = 'active'
                and source.status not in ('failed', 'deleted')
                and declaration.role = 'semantic_material'
            ) current
            where current.status is null
               or current.status not in ('succeeded', 'needs_attention')
            """,
            report_id,
            account_id,
        )
        never_enqueued: list[UUID] = []
        in_flight = 0
        failed = 0
        for row in rows:
            status = row["status"]
            # superseded 表示当前没有有效 run，与从未入队同处境——都靠补入队恢复，
            # 不能计入 in_flight，否则用户会一直等一个不存在的运行。
            if status is None or status == "superseded":
                never_enqueued.append(row["binding_id"])
            elif status == "failed":
                failed += 1
            else:
                in_flight += 1
        return UnfinishedFileAgentWork(
            never_enqueued_binding_ids=tuple(never_enqueued),
            in_flight_count=in_flight,
            failed_count=failed,
        )

    return await database.read(operation)


async def latest_material_set_snapshot(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> MaterialSetSnapshotRecord | None:
    """读取报告当前资料快照——created_at 表示最近一次同步确认时间，非首次创建时间。"""

    def operation(connection: sqlite3.Connection) -> MaterialSetSnapshotRecord | None:

        row = fetch_one(connection,
            """
            select account_id, workspace_id, snapshot_payload
            from material_set_snapshots
            where report_id = ?1 and account_id = ?2
            order by created_at desc, id desc
            limit 1
            """,
            report_id,
            account_id,
        )
        if row is None:
            return None
        return MaterialSetSnapshotRecord(
            account_id=row["account_id"],
            workspace_id=row["workspace_id"],
            snapshot=MaterialSetSnapshot.model_validate(row["snapshot_payload"]),
        )

    return await database.read(operation)


async def get_material_set_snapshot(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
    snapshot_id: UUID,
) -> MaterialSetSnapshotRecord:
    """按冻结身份读取资料集合，禁止报告生成误用后续快照。"""

    def operation(connection: sqlite3.Connection) -> MaterialSetSnapshotRecord:

        row = fetch_one(connection,
            """
            select account_id, workspace_id, snapshot_payload
            from material_set_snapshots
            where id = ?1 and report_id = ?2 and account_id = ?3
            """,
            snapshot_id,
            report_id,
            account_id,
        )
        if row is None:
            raise MaterialAgentPipelinePersistenceError("资料集合快照不存在")
        return MaterialSetSnapshotRecord(
            account_id=row["account_id"],
            workspace_id=row["workspace_id"],
            snapshot=MaterialSetSnapshot.model_validate(row["snapshot_payload"]),
        )

    return await database.read(operation)


async def load_file_agent_receipts(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
    dossier_ids: tuple[UUID, ...],
) -> tuple[FileAgentRunReceipt, ...]:
    """读取冻结 dossier 对应的运行收据，供内部审计包复盘。"""

    def operation(connection: sqlite3.Connection) -> tuple[FileAgentRunReceipt, ...]:

        if not dossier_ids:
            return ()
        rows = fetch_all(connection,
            """
            select run.receipt
            from file_dossiers dossier
            join file_agent_runs run on run.id = dossier.run_id
            where dossier.id in (select value from json_each(?1))
              and dossier.report_id = ?2 and dossier.account_id = ?3
            order by (select key from json_each(?1) where value = dossier.id)
            """,
            list(dossier_ids),
            report_id,
            account_id,
        )
        if len(rows) != len(dossier_ids) or any(row["receipt"] is None for row in rows):
            raise MaterialAgentPipelinePersistenceError(
                "资料快照对应的 File Agent 收据不完整"
            )
        return tuple(
            FileAgentRunReceipt.model_validate(row["receipt"])
            for row in rows
        )

    return await database.read(operation)


async def current_mapping_results(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
    snapshot_id: UUID | None = None,
) -> tuple[ValidatedMappingResult, ...]:
    """读取当前成功 Mapping 结果；指定 snapshot 时拒绝混入旧资料集合。"""

    def operation(connection: sqlite3.Connection) -> tuple[ValidatedMappingResult, ...]:

        rows = fetch_all(connection,
            """
            select result_payload
            from material_mapping_runs
            where report_id = ?1 and account_id = ?2 and status = 'succeeded'
              and snapshot_id = coalesce(?3, (
                SELECT id FROM material_set_snapshots
                WHERE report_id = ?1 AND account_id = ?2 ORDER BY created_at DESC, id DESC LIMIT 1
              ))
            order by scope_id
            """,
            report_id,
            account_id,
            snapshot_id,
        )
        return tuple(
            ValidatedMappingResult.model_validate(row["result_payload"])
            for row in rows
        )

    return await database.read(operation)


async def load_mapping_trace_records(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
    snapshot_id: UUID,
    scope_ids: tuple[str, ...],
) -> tuple[MappingTraceRecord, ...]:
    """读取 frozen mapping plan 对应的完整 trace 身份；不接受非计划 scope。"""

    def operation(connection: sqlite3.Connection) -> tuple[MappingTraceRecord, ...]:

        if not scope_ids:
            return ()
        rows = fetch_all(connection,
            """
            select id, scope_id, input_fingerprint, receipt
            from material_mapping_runs
            where account_id = ?1 and report_id = ?2 and snapshot_id = ?3
              and status = 'succeeded' and scope_id in (select value from json_each(?4))
            order by scope_id
            """,
            account_id,
            report_id,
            snapshot_id,
            list(scope_ids),
        )
        if len(rows) != len(scope_ids):
            raise MaterialAgentPipelinePersistenceError("冻结 Mapping plan 的 trace 运行不完整")
        records: list[MappingTraceRecord] = []
        for row in rows:
            receipt = row["receipt"]
            observation_run_id = receipt.get("observationRunId") if isinstance(receipt, dict) else None
            if not isinstance(observation_run_id, str) or not observation_run_id:
                raise MaterialAgentPipelinePersistenceError("Mapping 运行缺少 observation trace 身份")
            records.append(
                MappingTraceRecord(
                    run_id=row["id"],
                    scope_id=row["scope_id"],
                    input_fingerprint=row["input_fingerprint"],
                    observation_run_id=observation_run_id,
                )
            )
        if {record.scope_id for record in records} != set(scope_ids):
            raise MaterialAgentPipelinePersistenceError("Mapping trace scope 与冻结计划不一致")
        return tuple(records)

    return await database.read(operation)


async def material_pipeline_status(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
) -> MaterialPipelineStatus:
    """按当前报告汇总 File Agent、Image Agent 与 Mapping 的非终态和注意事项。"""

    def operation(connection: sqlite3.Connection) -> MaterialPipelineStatus:

        row = fetch_one(connection,
            """
            select
              (select count(*) from file_agent_runs
                where report_id = ?1 and account_id = ?2
                  and status in ('queued', 'running')) as file_queued_or_running,
              (select count(*) from image_agent_runs
                where report_id = ?1 and account_id = ?2
                  and status in ('queued', 'running')) as image_queued_or_running,
              (select count(*) from material_mapping_runs
                where report_id = ?1 and account_id = ?2
                  and status in ('queued', 'running')) as mapping_queued_or_running,
              (select count(*) from file_agent_runs
                where report_id = ?1 and account_id = ?2
                  and status = 'needs_attention') as file_needs_attention,
              (select count(*) from material_mapping_runs
                where report_id = ?1 and account_id = ?2
                  and status = 'needs_attention') as mapping_needs_attention,
              (select count(*) from file_agent_runs
                where report_id = ?1 and account_id = ?2 and status = 'failed') as file_failed,
              (select count(*) from material_mapping_runs
                where report_id = ?1 and account_id = ?2 and status = 'failed') as mapping_failed
            """,
            report_id,
            account_id,
        )
        return MaterialPipelineStatus(
            file_queued_or_running=int(row["file_queued_or_running"] or 0),
            mapping_queued_or_running=int(row["mapping_queued_or_running"] or 0),
            file_needs_attention=int(row["file_needs_attention"] or 0),
            mapping_needs_attention=int(row["mapping_needs_attention"] or 0),
            file_failed=int(row["file_failed"] or 0),
            mapping_failed=int(row["mapping_failed"] or 0),
            image_queued_or_running=int(row["image_queued_or_running"] or 0),
        )

    return await database.read(operation)
