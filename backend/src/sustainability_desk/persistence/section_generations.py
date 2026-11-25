# ABOUTME: 整节生成用量账本与原子页面写回——预留批次、完整成功计数、失败释放、state_seq 冲突不污染报告。
# ABOUTME: Report 是正文 SSOT；批次表只保存幂等、状态与块清单，不复制模型正文。
# ABOUTME(en): Whole-section generation ledger and atomic write-back with leased batches,
# ABOUTME(en): failure release. Report is the prose SSOT; the batch table keeps idempotency, status, block lists.
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from typing import Any, Literal
from uuid import UUID

import sqlite3

from sustainability_desk.accounts.service import CapabilityDeniedError
from sustainability_desk.persistence import reports as reports_dal
from sustainability_desk.persistence.sqlite_db import (
    SQLiteDatabase,
    fetch_value,
    fetch_one,
    execute,
)


from sustainability_desk.contract.stored_report_state import StoredReportStateV4
from sustainability_desk.contract.knowledge_packages import KnowledgePackage
from sustainability_desk.contract.generation_results import (
    _is_allowed_omission as _is_allowed_omission,
    apply_generation_results as apply_generation_results,
    material_gated_block_ids as material_gated_block_ids,
    unsuccessful_generation_results as unsuccessful_generation_results,
)
from sustainability_desk.contract.models import Report


BATCH_LEASE = timedelta(minutes=15)

class GenerationBatchError(Exception):
    """整节生成账本的业务错误基类。"""


class GenerationAlreadyRunningError(GenerationBatchError):
    """同一报告页面已有未过期的生成批次。"""


class GenerationIdempotencyConflictError(GenerationBatchError):
    """幂等键已用于其他报告、页面或失败请求。"""


class GenerationStateConflictError(GenerationBatchError):
    """客户端基于的状态快照已过期。"""


class GenerationBatchStatusConflictError(GenerationBatchError):
    """批次租约已过期，或批次已被其他事务终结。"""


@dataclass(frozen=True)
class GenerationBatch:
    id: UUID
    account_id: UUID
    report_id: UUID
    section_key: str
    mode: Literal["initial", "regeneration"]
    expected_block_ids: tuple[str, ...]
    status: Literal["started", "succeeded", "failed"]
    idempotency_key: UUID
    base_state_seq: int
    input_fingerprint: str
    replayed: bool = False


def _batch(row: sqlite3.Row, *, replayed: bool = False) -> GenerationBatch:
    return GenerationBatch(
        id=row["id"],
        account_id=row["account_id"],
        report_id=row["report_id"],
        section_key=row["section_key"],
        mode=row["mode"],
        expected_block_ids=tuple(row["expected_block_ids"]),
        status=row["status"],
        idempotency_key=row["idempotency_key"],
        base_state_seq=row["base_state_seq"],
        input_fingerprint=row["input_fingerprint"],
        replayed=replayed,
    )


def section_generation_input_fingerprint(
    report: Report,
    section_key: str,
    *,
    allow_synthetic_definition_fallback: bool = False,
    material_set_fingerprint: str | None = None,
) -> str:
    """用目标页面每个生成块实际可见的 ModelContext 计算稳定输入指纹。

    ``allow_synthetic_definition_fallback`` 仅供合成模板测试使用；产品调用必须保持默认值。

    ``material_set_fingerprint`` 是冻结资料集合的指纹。整节重写开始消费冻结 Mapping 之后，
    资料变化必须让指纹变化，否则新鲜度会在资料已更新时恒报 `fresh`——用户看不到「可更新」。
    报告级指纹同样把 `materialSet` 折进去（见 `lightweight_report_generation`）。
    """
    from sustainability_desk.llm.generate_all import blocks_for_section
    from sustainability_desk.llm.generate import prepare_generation_context
    from sustainability_desk.llm.table_gen import prepare_table_model_context

    contexts = [
        {
            "blockId": block.id,
            "context": (
                prepare_table_model_context(block.id, report)
                if block.type == "table"
                else prepare_generation_context(
                    block.id,
                    report,
                    allow_synthetic_definition_fallback=allow_synthetic_definition_fallback,
                )[1]
            ).model_dump(mode="json"),
        }
        for block in blocks_for_section(report, section_key)
    ]
    encoded = json.dumps(
        {"contexts": contexts, "materialSet": material_set_fingerprint},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(encoded.encode("utf-8")).hexdigest()


async def reserve_batch(
    database: SQLiteDatabase,
    *,
    account_id: UUID,
    report_id: UUID,
    section_key: str,
    expected_block_ids: tuple[str, ...],
    idempotency_key: UUID,
    base_state_seq: int,
    input_fingerprint: str,
) -> GenerationBatch:
    """Reserve one batch per section and settle expired attempts before retrying."""

    def operation(connection: sqlite3.Connection) -> GenerationBatch:
        reports_dal.read_report_summary(connection, account_id, report_id)
        known = fetch_one(connection,
            "select * from section_regeneration_batches where account_id = ?1 and idempotency_key = ?2",
            account_id,
            idempotency_key,
        )
        if known is not None:
            same_scope = (
                known["report_id"] == report_id and known["section_key"] == section_key
            )
            if (
                not same_scope
                or tuple(known["expected_block_ids"]) != expected_block_ids
            ):
                raise GenerationIdempotencyConflictError(str(idempotency_key))
            if known["status"] == "succeeded":
                return _batch(known, replayed=True)
            if known["status"] == "started":
                raise GenerationAlreadyRunningError(section_key)
            raise GenerationIdempotencyConflictError(str(idempotency_key))

        current_seq = fetch_value(connection,
            "select state_seq from report_states where report_id = ?1", report_id
        )
        if current_seq != base_state_seq:
            raise GenerationStateConflictError(section_key)

        execute(connection,
            """
            update section_regeneration_batches
            set status = 'failed', failure_reason = 'lease_expired', finished_at = utc_now()
            where report_id = ?1 and section_key = ?2 and status = 'started'
              and lease_expires_at <= utc_now()
            """,
            report_id,
            section_key,
        )
        active = fetch_value(connection,
            """
            select 1 from section_regeneration_batches
            where report_id = ?1 and section_key = ?2 and status = 'started'
            """,
            report_id,
            section_key,
        )
        if active is not None:
            raise GenerationAlreadyRunningError(section_key)

        has_initial = fetch_value(connection,
            """
            select 1 from section_regeneration_batches
            where report_id = ?1 and section_key = ?2 and status = 'succeeded'
            limit 1
            """,
            report_id,
            section_key,
        )
        mode = "regeneration" if has_initial is not None else "initial"
        row = fetch_one(connection,
            """
            insert into section_regeneration_batches
              (account_id, report_id, section_key, mode, expected_block_ids, status,
               idempotency_key, base_state_seq, lease_expires_at, input_fingerprint)
            values (?1, ?2, ?3, ?4, ?5, 'started', ?6, ?7, ?8, ?9)
            returning *
            """,
            account_id,
            report_id,
            section_key,
            mode,
            list(expected_block_ids),
            idempotency_key,
            base_state_seq,
            datetime.now(timezone.utc) + BATCH_LEASE,
            input_fingerprint,
        )
        return _batch(row)

    return await database.write(operation)


def _fail_batch(connection: sqlite3.Connection, batch_id: UUID, reason: str) -> None:
    execute(
        connection,
        """UPDATE section_regeneration_batches
           SET status = 'failed', failure_reason = ?, finished_at = utc_now()
           WHERE id = ? AND status = 'started'""",
        reason[:500], batch_id,
    )


async def fail_batch(database: SQLiteDatabase, batch_id: UUID, reason: str) -> None:
    """Release the reservation of an active request without changing successful batches."""
    await database.write(lambda connection: _fail_batch(connection, batch_id, reason))


def public_results_from_state(
    state: dict[str, Any], expected_block_ids: tuple[str, ...]
) -> list[dict[str, Any]]:
    """从 Report 状态 SSOT 投影整节 API 响应；用于成功响应与幂等重放。"""
    generated = state.get("generatedBlocks") or {}
    tables = state.get("tableBlocks") or {}
    out: list[dict[str, Any]] = []
    for block_id in expected_block_ids:
        if block_id in tables:
            out.append(
                {"block_id": block_id, "rows": tables[block_id].get("children") or []}
            )
            continue
        block = generated.get(block_id) or {}
        content = block.get("content") or []
        text = "".join(
            str(item.get("text") or "")
            for item in content
            if isinstance(item, dict) and item.get("kind") == "text"
        )
        out.append({"block_id": block_id, "text": text})
    return out


async def complete_batch(
    database: SQLiteDatabase,
    *,
    batch: GenerationBatch,
    results: list[dict[str, Any]],
    package: KnowledgePackage,
    company_business_summary: str | None = None,
    input_fingerprint: str | None = None,
) -> int:
    """同一事务内以 state_seq 写入页面补丁并把批次成功化；冲突时只留下 failed 批次。"""

    def operation(connection: sqlite3.Connection) -> int | GenerationBatchError:
        ledger = fetch_one(
            connection, "SELECT * FROM section_regeneration_batches WHERE id = ?", batch.id,
        )
        if ledger is None or ledger["status"] != "started" or _batch(ledger) != batch:
            return GenerationBatchStatusConflictError(batch.section_key)
        if ledger["lease_expires_at"] <= datetime.now(timezone.utc):
            _fail_batch(connection, batch.id, "lease_expired")
            return GenerationBatchStatusConflictError(batch.section_key)
        try:
            current = reports_dal.lock_lightweight_v4_state(
                connection, batch.account_id, batch.report_id, batch.base_state_seq,
            )
        except (CapabilityDeniedError, reports_dal.ReportNotFoundError, reports_dal.StateConflictError):
            _fail_batch(connection, batch.id, "state_conflict")
            return GenerationStateConflictError(batch.section_key)

        patched = apply_generation_results(
            current.state.model_dump(mode="json", by_alias=True), batch.expected_block_ids, results,
            package=package, company_business_summary=company_business_summary,
        )
        seq = reports_dal.compare_and_set_report_state(
            connection, batch.report_id, batch.base_state_seq, StoredReportStateV4.model_validate(patched),
        )
        if seq is None:
            raise GenerationStateConflictError(batch.section_key)
        fingerprint = input_fingerprint or ledger["input_fingerprint"]
        execute(
            connection,
            """
            UPDATE section_regeneration_batches
            SET status = 'succeeded', failure_reason = '', finished_at = utc_now(),
                input_fingerprint = ?, result = ? WHERE id = ?
            """,
            fingerprint, {"stateSeq": seq, "inputFingerprint": fingerprint}, batch.id,
        )
        reports_dal.append_report_event(
            connection, batch.report_id, actor="llm", event_type="section_generation_succeeded",
            payload={
                "batchId": str(batch.id), "sectionKey": batch.section_key, "mode": batch.mode,
                "blockCount": len(batch.expected_block_ids), "stateSeq": seq,
            },
        )
        return seq

    result = await database.write(operation)
    if isinstance(result, GenerationBatchError):
        raise result
    return result


async def latest_successful_input_fingerprint(
    database: SQLiteDatabase,
    *,
    report_id: UUID,
    section_key: str,
) -> str | None:
    """读取目标页面最近一次完整成功生成所冻结的输入指纹。"""

    def operation(connection: sqlite3.Connection) -> str | None:
        value = fetch_value(connection,
            """
            select input_fingerprint
            from section_regeneration_batches
            where report_id = ?1 and section_key = ?2 and status = 'succeeded'
            -- 次序列用 started_at：本表没有 created_at，它就是创建时刻（DEFAULT utc_now()），
            -- 且与迁移里的 section_regeneration_batches_section_idx 同序，可直接走该索引。
            order by finished_at desc, started_at desc
            limit 1
            """,
            report_id,
            section_key,
        )
        return value or None

    return await database.read(operation)
