# ABOUTME(en): Owns SQLite report metadata, current V4 state and ordinary report audit events.
# ABOUTME(en): User saves and worker completions share one compare-and-set operation.
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any, Literal
from uuid import UUID, uuid4

from sustainability_desk.accounts.report_execution_scope import (
    execution_scope_kind_for_profile,
)
from sustainability_desk.accounts.service import (
    CapabilityDeniedError,
    active_report_slot_limit,
)
from sustainability_desk.contract.report_profiles import (
    ReportType,
    require_report_profile,
)
from sustainability_desk.contract.stored_report_state import (
    SERVER_OWNED_STATE_FIELDS,
    StoredReportMetaV4,
    StoredReportStateV4,
)
from sustainability_desk.persistence.sqlite_accounts import (
    get_account_context_for_account,
)
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase, fetch_all, utc_timestamp
from sustainability_desk.persistence.sqlite_worker_queue import supersede_worker_run


@dataclass(frozen=True)
class ReportSummary:
    id: UUID
    title: str
    report_type: str
    report_profile_id: str
    data_classification: Literal["synthetic", "customer"]
    created_under_profile_id: str
    contract_version: str
    status: str
    created_at: str
    updated_at: str
    # 列表显示名派生源：state.fields 中的公司注册名（创建路径与旧行读不到时为 None）。
    company_registered_name: str | None = None


@dataclass(frozen=True)
class ReportState:
    report_id: UUID
    state: dict[str, Any]
    state_seq: int
    contract_version: str


@dataclass(frozen=True)
class LockedLightweightReportState:
    """结构化输入事务内锁定的轻量版 V4 状态与最小 Report 元数据。"""

    report_id: UUID
    title: str
    report_profile_id: str
    state: StoredReportStateV4
    state_seq: int
    contract_version: str


class StateConflictError(Exception):
    """state_seq 不匹配：调用方持有的快照已过期。"""

    def __init__(
        self,
        report_id: str,
        *,
        current: LockedLightweightReportState | None = None,
    ) -> None:
        self.current = current
        super().__init__(report_id)


class ReportNotFoundError(Exception):
    """报告不存在或不属于当前 Account。"""


class ReportProfileMismatchError(Exception):
    """结构化输入端点只接受轻量版 V4 Report。"""


class ActiveReportLimitError(Exception):
    """Account 的活跃报告数量已达 Profile 上限。

    account_id 是排查用的上下文，不是给用户看的文案：若被 `str(exc)` 原样透传到
    创建端点的 403 detail，界面会把账户内部 id 当成错误提示显示出来
    （用户看到一串裸 UUID，既无可行动信息又泄露内部标识）。
    面向用户的说明由 API 边界按范围名额生成，本层只携带事实。
    """

    def __init__(self, account_id: str, *, limit: int, scope: str) -> None:
        super().__init__(f"Account {account_id} 的 {scope} 活跃报告已达上限 {limit}")
        self.account_id = account_id
        self.limit = limit
        self.scope = scope


def _preserve_server_owned(
    requested: StoredReportStateV4,
    locked: StoredReportStateV4,
    *,
    writes: frozenset[str],
) -> StoredReportStateV4:
    """以锁内权威值覆盖服务端拥有字段；`writes` 声明的字段除外。

    保全集合派生自 `SERVER_OWNED_STATE_FIELDS`（合同侧唯一声明处），不在此枚举：
    契约新增报告级字段时默认受保护，不必记得回到这里补一行。

    `writes` 是本次调用方**有权改写**的字段。generic 客户端通道传空集——它只能
    原样往返服务端事实；服务端专用写入器只声明自己那一个字段，从而写得进去、
    又碰不到别人的地盘。保全与 CAS 在同一事务同一行锁内，锁内旧值定义上不陈旧。
    """

    protected = SERVER_OWNED_STATE_FIELDS - writes
    meta_updates = {
        name.removeprefix("meta."): getattr(
            locked.meta or StoredReportMetaV4(), name.removeprefix("meta.")
        )
        for name in protected
        if name.startswith("meta.")
    }
    top_updates: dict[str, Any] = {
        name: getattr(locked, name) for name in protected if "." not in name
    }
    if meta_updates:
        top_updates["meta"] = (requested.meta or StoredReportMetaV4()).model_copy(
            update=meta_updates
        )
    return requested.model_copy(update=top_updates)


def prepare_state_write(
    requested: StoredReportStateV4,
    current: StoredReportStateV4,
    *,
    validate: Callable[[StoredReportStateV4], None] | None,
    transform: Callable[[StoredReportStateV4], StoredReportStateV4] | None,
    writes: frozenset[str],
) -> StoredReportStateV4:
    """Protect authoritative fields, then transform and validate the state to be written."""
    next_state = _preserve_server_owned(requested, current, writes=writes)
    if transform is not None:
        next_state = transform(next_state)
    if validate is not None:
        validate(next_state)
    return next_state


def initialize_reports(connection: sqlite3.Connection) -> None:
    """Create the report tables after accounts inside the caller's schema transaction."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS reports (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            report_type TEXT NOT NULL CHECK (report_type = 'lightweight'),
            report_profile_id TEXT NOT NULL,
            data_classification TEXT NOT NULL CHECK (data_classification IN ('customer', 'synthetic')),
            created_under_profile_id TEXT NOT NULL,
            contract_version TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (id, account_id)
        ) STRICT
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS reports_account_idx ON reports (account_id, status)"
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS report_states (
            report_id TEXT PRIMARY KEY REFERENCES reports (id) ON DELETE CASCADE,
            state TEXT NOT NULL CHECK (json_type(state) = 'object'),
            state_seq INTEGER NOT NULL DEFAULT 1 CHECK (state_seq >= 1),
            updated_at TEXT NOT NULL
        ) STRICT
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS report_events (
            id INTEGER PRIMARY KEY,
            report_id TEXT NOT NULL REFERENCES reports (id) ON DELETE CASCADE,
            actor TEXT NOT NULL CHECK (actor IN ('user', 'system', 'llm')),
            event_type TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}' CHECK (json_type(payload) = 'object'),
            created_at TEXT NOT NULL
        ) STRICT
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS report_events_report_idx ON report_events (report_id, id)"
    )


def _timestamp() -> str:
    return utc_timestamp(datetime.now(UTC))


def _state_json(state: StoredReportStateV4) -> str:
    return json.dumps(
        state.model_dump(mode="json", by_alias=True),
        ensure_ascii=False,
        allow_nan=False,
    )


def _require_report_edit(connection: sqlite3.Connection, account_id: UUID) -> None:
    context = get_account_context_for_account(connection, account_id)
    if not context.can_edit_existing:
        raise CapabilityDeniedError("Account 当前不能编辑报告")


def _summary(row: sqlite3.Row) -> ReportSummary:
    company = row["company_name"] if "company_name" in row.keys() else None
    return ReportSummary(
        id=UUID(row["id"]),
        title=row["title"],
        report_type=row["report_type"],
        report_profile_id=row["report_profile_id"],
        data_classification=row["data_classification"],
        created_under_profile_id=row["created_under_profile_id"],
        contract_version=row["contract_version"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        company_registered_name=str(company).strip() or None
        if company is not None
        else None,
    )


def append_report_event(
    connection: sqlite3.Connection,
    report_id: UUID,
    *,
    actor: Literal["user", "system", "llm"],
    event_type: str,
    payload: dict[str, Any] | None = None,
) -> None:
    """Append audit metadata in the caller's transaction after it checks authorization."""
    if not connection.in_transaction:
        raise RuntimeError("A report event requires an active write transaction")
    connection.execute(
        "INSERT INTO report_events (report_id, actor, event_type, payload, created_at) VALUES (?, ?, ?, ?, ?)",
        (
            str(report_id),
            actor,
            event_type,
            json.dumps(payload or {}, ensure_ascii=False, allow_nan=False),
            _timestamp(),
        ),
    )


async def create_report(
    database: SQLiteDatabase,
    account_id: UUID,
    *,
    title: str,
    report_type: ReportType,
    report_profile_id: str,
    data_classification: Literal["synthetic", "customer"],
    contract_version: str,
    initial_state: StoredReportStateV4,
) -> ReportSummary:
    """Create an authorized report, its initial V4 state and its audit event atomically."""
    if require_report_profile(report_profile_id).report_type != report_type:
        raise ReportProfileMismatchError(report_profile_id)
    serialized = _state_json(initial_state)
    report_id = uuid4()

    def write(connection: sqlite3.Connection) -> ReportSummary:
        context = get_account_context_for_account(connection, account_id)
        if not context.active:
            raise CapabilityDeniedError("当前账户不能创建该类型报告")
        scope = execution_scope_kind_for_profile(context.profile_id)
        limit = active_report_slot_limit(
            context, created_under_profile_id=context.profile_id
        )
        active = connection.execute(
            "SELECT created_under_profile_id FROM reports WHERE account_id = ? AND status = 'active'",
            (str(account_id),),
        )
        if (
            sum(execution_scope_kind_for_profile(item[0]) == scope for item in active)
            >= limit
        ):
            raise ActiveReportLimitError(str(account_id), limit=limit, scope=scope)

        now = _timestamp()
        row = connection.execute(
            """
            INSERT INTO reports (
                id, account_id, title, report_type, report_profile_id, data_classification,
                created_under_profile_id, contract_version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            RETURNING *
            """,
            (
                str(report_id),
                str(account_id),
                title,
                report_type,
                report_profile_id,
                data_classification,
                context.profile_id,
                contract_version,
                now,
                now,
            ),
        ).fetchone()
        connection.execute(
            "INSERT INTO report_states (report_id, state, updated_at) VALUES (?, ?, ?)",
            (str(report_id), serialized, now),
        )
        connection.execute(
            "UPDATE accounts SET last_active_at = ? WHERE id = ?",
            (now, str(account_id)),
        )
        append_report_event(
            connection,
            report_id,
            actor="user",
            event_type="report_created",
            payload={
                "contractVersion": contract_version,
                "profileId": context.profile_id,
                "reportType": report_type,
                "reportProfileId": report_profile_id,
                "dataClassification": data_classification,
            },
        )
        return _summary(row)

    return await database.write(write)


async def list_reports(
    database: SQLiteDatabase, account_id: UUID
) -> list[ReportSummary]:
    """List account-owned reports, with active reports first and the company name projected from V4."""

    def read(connection: sqlite3.Connection) -> list[ReportSummary]:
        get_account_context_for_account(connection, account_id)
        rows = connection.execute(
            """
            SELECT r.*, rs.state ->> '$.fields.company_registered_name' AS company_name
            FROM reports r LEFT JOIN report_states rs ON rs.report_id = r.id
            WHERE r.account_id = ?
            ORDER BY (r.status = 'active') DESC, r.updated_at DESC, r.id
            """,
            (str(account_id),),
        )
        return [_summary(row) for row in rows]

    return await database.read(read)


def read_report_summary(
    connection: sqlite3.Connection, account_id: UUID, report_id: UUID
) -> ReportSummary:
    """Read metadata for an active report owned by the account."""
    get_account_context_for_account(connection, account_id)
    row = connection.execute(
        """SELECT r.*, rs.state ->> '$.fields.company_registered_name' AS company_name
           FROM reports r JOIN report_states rs ON rs.report_id = r.id
           WHERE r.id = ? AND r.account_id = ? AND r.status = 'active'""",
        (str(report_id), str(account_id)),
    ).fetchone()
    if row is None:
        raise ReportNotFoundError(str(report_id))
    return _summary(row)


def read_lightweight_v4_state(
    connection: sqlite3.Connection, account_id: UUID, report_id: UUID
) -> LockedLightweightReportState:
    """Read the authorized V4 snapshot, which stays current within a reserved writer transaction."""
    get_account_context_for_account(connection, account_id)
    row = connection.execute(
        """
        SELECT s.state, s.state_seq, r.title, r.report_type, r.report_profile_id, r.contract_version
        FROM report_states s JOIN reports r ON r.id = s.report_id
        WHERE s.report_id = ? AND r.account_id = ? AND r.status = 'active'
        """,
        (str(report_id), str(account_id)),
    ).fetchone()
    if row is None:
        raise ReportNotFoundError(str(report_id))
    if row["report_type"] != "lightweight":
        raise ReportProfileMismatchError(str(report_id))
    try:
        state = StoredReportStateV4.model_validate_json(row["state"])
    except ValueError as error:
        raise ReportProfileMismatchError(str(report_id)) from error
    return LockedLightweightReportState(
        report_id=report_id,
        title=row["title"],
        report_profile_id=row["report_profile_id"],
        state=state,
        state_seq=row["state_seq"],
        contract_version=row["contract_version"],
    )


async def get_state(
    database: SQLiteDatabase, account_id: UUID, report_id: UUID
) -> ReportState:
    """Project the authorized stored state in the existing report response shape."""
    current = await database.read(
        partial(read_lightweight_v4_state, account_id=account_id, report_id=report_id)
    )
    return ReportState(
        report_id=current.report_id,
        state=current.state.model_dump(mode="json", by_alias=True),
        state_seq=current.state_seq,
        contract_version=current.contract_version,
    )


def compare_and_set_report_state(
    connection: sqlite3.Connection,
    report_id: UUID,
    expected_state_seq: int,
    state: StoredReportStateV4,
) -> int | None:
    """Write validated V4 at the expected sequence and return the new sequence, or None.

    The caller must authorize the account and report, check any lease and append its own
    event or revision in the same write transaction. This function never commits.
    """
    if not connection.in_transaction:
        raise RuntimeError("A report state update requires an active write transaction")
    now = _timestamp()
    row = connection.execute(
        """
        UPDATE report_states SET state = ?, state_seq = state_seq + 1, updated_at = ?
        WHERE report_id = ? AND state_seq = ?
        RETURNING state_seq
        """,
        (_state_json(state), now, str(report_id), expected_state_seq),
    ).fetchone()
    if row is None:
        return None
    connection.execute(
        "UPDATE reports SET updated_at = ? WHERE id = ?", (now, str(report_id))
    )
    return row[0]


async def put_state(
    database: SQLiteDatabase,
    account_id: UUID,
    report_id: UUID,
    state: dict[str, Any],
    base_seq: int,
    *,
    validate: Callable[[StoredReportStateV4], None] | None = None,
    transform: Callable[[StoredReportStateV4], StoredReportStateV4] | None = None,
    writes: frozenset[str] = frozenset(),
) -> int:
    """Save an owned report's V4 state and append its ordinary audit event atomically."""
    requested = StoredReportStateV4.model_validate(state)
    if unknown := writes - SERVER_OWNED_STATE_FIELDS:
        raise ValueError(f"Unknown server-owned state fields: {sorted(unknown)}")

    def write(connection: sqlite3.Connection) -> int:
        _require_report_edit(connection, account_id)
        current = read_lightweight_v4_state(connection, account_id, report_id)
        if current.state_seq != base_seq:
            raise StateConflictError(str(report_id), current=current)
        next_state = prepare_state_write(
            requested,
            current.state,
            validate=validate,
            transform=transform,
            writes=writes,
        )
        new_seq = compare_and_set_report_state(
            connection, report_id, base_seq, next_state
        )
        if new_seq is None:
            raise StateConflictError(str(report_id))
        append_report_event(
            connection,
            report_id,
            actor="user",
            event_type="state_saved",
            payload={"stateSeq": new_seq},
        )
        return new_seq

    return await database.write(write)


def mark_report_archived(
    connection: sqlite3.Connection, account_id: UUID, report_id: UUID
) -> None:
    """Archive an authorized report and audit it in the caller's write transaction."""
    if not connection.in_transaction:
        raise RuntimeError("Report archival requires an active write transaction")
    get_account_context_for_account(connection, account_id)
    result = connection.execute(
        """
        UPDATE reports SET status = 'archived', updated_at = ?
        WHERE id = ? AND account_id = ? AND status = 'active'
        """,
        (_timestamp(), str(report_id), str(account_id)),
    )
    if result.rowcount == 0:
        raise ReportNotFoundError(str(report_id))
    append_report_event(
        connection, report_id, actor="user", event_type="report_archived"
    )

async def get_report_summary(database: SQLiteDatabase, account_id: UUID, report_id: UUID) -> ReportSummary:
    """Read one active report within the supplied account."""
    return await database.read(partial(read_report_summary, account_id=account_id, report_id=report_id))


async def assert_report_owner(database: SQLiteDatabase, account_id: UUID, report_id: UUID) -> None:
    """Reject identifiers that do not name an active report owned by this account."""
    await get_report_summary(database, account_id, report_id)


async def get_lightweight_v4_snapshot(
    database: SQLiteDatabase, account_id: UUID, report_id: UUID
) -> LockedLightweightReportState:
    """Read the current authorized V4 state in one SQLite snapshot."""
    return await database.read(partial(read_lightweight_v4_state, account_id=account_id, report_id=report_id))


def lock_lightweight_v4_state(
    connection: sqlite3.Connection, account_id: UUID, report_id: UUID, expected_state_seq: int
) -> LockedLightweightReportState:
    """Read and compare the state sequence after the caller has reserved the writer."""
    _require_report_edit(connection, account_id)
    current = read_lightweight_v4_state(connection, account_id, report_id)
    if current.state_seq != expected_state_seq:
        raise StateConflictError(str(report_id), current=current)
    return current


def save_locked_lightweight_v4_state(
    connection: sqlite3.Connection,
    *,
    locked: LockedLightweightReportState,
    state: StoredReportStateV4,
    event_type: str,
    event_payload: dict[str, Any],
) -> int:
    """Save the caller's checked state and its audit event in the current write."""
    seq = compare_and_set_report_state(connection, locked.report_id, locked.state_seq, state)
    if seq is None:
        raise StateConflictError(str(locked.report_id), current=locked)
    append_report_event(
        connection, locked.report_id, actor="user", event_type=event_type,
        payload={**event_payload, "stateSeq": seq},
    )
    return seq


async def archive_report(database: SQLiteDatabase, account_id: UUID, report_id: UUID) -> tuple[str, ...]:
    """Archive a report, invalidate its pending work and return paths of its private originals."""
    def operation(connection: sqlite3.Connection) -> tuple[str, ...]:
        mark_report_archived(connection, account_id, report_id)
        connection.execute(
            "UPDATE material_workspaces SET status = 'archived', updated_at = utc_now() WHERE report_id = ? AND account_id = ?",
            (str(report_id), str(account_id)),
        )
        for run in fetch_all(
            connection, "SELECT id FROM worker_runs WHERE report_id = ? AND status IN ('queued', 'running')",
            report_id,
        ):
            supersede_worker_run(connection, UUID(run["id"]))
        originals = fetch_all(
            connection,
            """
            SELECT source.object_path FROM material_sources source
            JOIN material_workspaces workspace ON workspace.id = source.workspace_id
            WHERE workspace.report_id = ? AND workspace.account_id = ? AND source.object_path <> ''
            """,
            report_id, account_id,
        )
        return tuple(row["object_path"] for row in originals)

    return await database.write(operation)
