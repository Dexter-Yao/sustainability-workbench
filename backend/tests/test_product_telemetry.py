# ABOUTME(en): Tests persisted telemetry payloads and failures at the product write boundary.
from __future__ import annotations

import sqlite3
from uuid import uuid4

import pytest

from sqlite_test_support import create_report, read_rows
from sustainability_desk.persistence.product_telemetry import (
    is_known_error_kind,
    is_known_screen,
    record_export_blocked,
    record_page_error,
    record_page_reached,
)


@pytest.fixture
async def report_id(database, workbench):
    return (await create_report(database, workbench[1].account_id)).id


async def test_telemetry_persists_only_screen_id_error_kind_and_issue_codes(database, report_id):
    await record_page_reached(database, report_id, "topic-questions")
    await record_page_error(database, report_id, "report-document", "chunk_load_error")
    await record_export_blocked(database, report_id, ("missing_metric", "empty_block"))

    events = await read_rows(
        database, 'SELECT event_type, payload AS "payload [JSON_TEXT]" FROM report_events WHERE report_id = ? AND event_type IN '
        "('page_reached', 'page_error', 'workbench_export_blocked') ORDER BY id", report_id,
    )
    assert [(row["event_type"], row["payload"]) for row in events] == [
        ("page_reached", {"screenId": "topic-questions"}),
        ("page_error", {"screenId": "report-document", "kind": "chunk_load_error"}),
        ("workbench_export_blocked", {"issueCodes": ["missing_metric", "empty_block"], "issueCount": 2}),
    ]


async def test_unknown_values_are_dropped_without_failure(database, report_id):
    await record_page_reached(database, report_id, "unrecognized-screen")
    await record_page_error(database, report_id, "report-document", "unrecognized-error")
    events = await read_rows(database, "SELECT id FROM report_events WHERE event_type IN ('page_reached', 'page_error')")
    assert events == []


async def test_write_failure_never_propagates():
    class UnavailableDatabase:
        async def write(self, _operation):
            raise sqlite3.OperationalError("unable to open database file")

    database = UnavailableDatabase()
    await record_page_reached(database, uuid4(), "report-document")
    await record_page_error(database, uuid4(), "report-document", "runtime_error")
    await record_export_blocked(database, uuid4(), ("missing_metric",))


def test_enumerations_are_closed():
    assert is_known_screen("report-document") and not is_known_screen("unknown-page")
    assert is_known_error_kind("render_error") and not is_known_error_kind("custom")
