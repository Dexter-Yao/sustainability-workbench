# ABOUTME: 产品使用观测的写入边界——页面到达、前端错误与导出拦截，统一落 report_events。
# ABOUTME: 只接受受控枚举与稳定标识；错误消息、用户输入与堆栈不进入本表，避免审计表承载用户数据。
# ABOUTME(en): Write boundary for product usage observation — screen reached, frontend errors, blocked exports,
# ABOUTME(en): all into report_events. Accepts controlled enums and stable ids only; no user input or stacks.
from __future__ import annotations

import logging
import sqlite3
from typing import Literal
from uuid import UUID


from sustainability_desk.persistence.reports import append_report_event
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase

logger = logging.getLogger(__name__)

# 页面标识取自前端既有 screenId，不另立命名体系。
type ScreenId = Literal[
    "report-config",
    "materiality-scoring",
    "quantitative-intake",
    "input-path",
    "topic-questions",
    "materials-upload",
    "materials-processing",
    "report-document",
    "report-generation",
    "reports",
]

# 错误只按类型分档：具体消息可能含用户填写的企业信息，不落审计表。
type FrontendErrorKind = Literal[
    "render_error",  # React 渲染期异常（ErrorBoundary 捕获）
    "unhandled_rejection",  # 未处理的 Promise 拒绝
    "runtime_error",  # window.onerror
    "chunk_load_error",  # 静态资源加载失败，通常是发布期缓存错配
]

_SCREEN_IDS: frozenset[str] = frozenset(
    (
        "report-config",
        "materiality-scoring",
        "quantitative-intake",
        "input-path",
        "topic-questions",
        "materials-upload",
        "materials-processing",
        "report-document",
        "report-generation",
        "reports",
    )
)

_ERROR_KINDS: frozenset[str] = frozenset(
    ("render_error", "unhandled_rejection", "runtime_error", "chunk_load_error")
)


def is_known_screen(screen_id: str) -> bool:
    return screen_id in _SCREEN_IDS


def is_known_error_kind(kind: str) -> bool:
    return kind in _ERROR_KINDS


async def _record_event(
    database: SQLiteDatabase,
    report_id: UUID,
    *,
    actor: Literal["user", "system"],
    event_type: str,
    payload: dict[str, object],
) -> None:
    try:
        await database.write(lambda connection: append_report_event(
            connection, report_id, actor=actor, event_type=event_type, payload=payload,
        ))
    except sqlite3.Error:
        logger.exception("产品观测写入失败 event_type=%s report_id=%s", event_type, report_id)


async def record_page_reached(
    database: SQLiteDatabase, report_id: UUID, screen_id: str
) -> None:
    """Record a known screen without making the product action depend on telemetry."""
    if not is_known_screen(screen_id):
        logger.warning("忽略未知 screenId 的页面到达事件")
        return
    await _record_event(database, report_id, actor="user", event_type="page_reached", payload={"screenId": screen_id})


async def record_page_error(
    database: SQLiteDatabase, report_id: UUID, screen_id: str, kind: str
) -> None:
    """Record the screen and error category without browser messages or stacks."""
    if not is_known_screen(screen_id) or not is_known_error_kind(kind):
        logger.warning("忽略未知形态的前端错误事件")
        return
    await _record_event(
        database, report_id, actor="user", event_type="page_error", payload={"screenId": screen_id, "kind": kind},
    )


async def record_export_blocked(
    database: SQLiteDatabase, report_id: UUID, issue_codes: tuple[str, ...]
) -> None:
    """Record diagnostic codes from a blocked export without report content."""
    await _record_event(
        database, report_id, actor="system", event_type="workbench_export_blocked",
        payload={"issueCodes": list(issue_codes), "issueCount": len(issue_codes)},
    )
