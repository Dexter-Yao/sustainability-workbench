# ABOUTME(en): Records frontend error categories and export diagnostic codes in the local report log.
# ABOUTME(en): The events contain stable identifiers and omit browser messages, user input and stack traces.
from __future__ import annotations

import logging
import sqlite3
from typing import Literal
from uuid import UUID


from sustainability_desk.persistence.reports import append_report_event
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase

logger = logging.getLogger(__name__)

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
    """Check whether the report log accepts this screen ID."""
    return screen_id in _SCREEN_IDS


def is_known_error_kind(kind: str) -> bool:
    """Check whether the report log accepts this frontend error category."""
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
        logger.exception("本机排障事件写入失败 event_type=%s report_id=%s", event_type, report_id)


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
