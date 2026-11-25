# ABOUTME(en): Checks the installed local workbench schema and its referential constraints.
import sqlite3
from uuid import uuid4

import pytest

from sqlite_test_support import create_report, insert_account, read_rows, write_sql


async def test_schema_has_one_queue_and_no_external_identity_tables(database):
    rows = await read_rows(database, "SELECT name FROM sqlite_schema WHERE type = 'table'")
    tables = {row["name"] for row in rows}
    assert {"accounts", "reports", "report_states", "material_workspaces", "worker_runs",
            "file_agent_run_details", "mapping_run_details", "lightweight_report_revisions"} <= tables
    assert not {"account_identities", "file_agent_runs", "material_mapping_runs"} & tables
    assert await read_rows(database, "PRAGMA foreign_key_check") == []


async def test_material_workspace_cannot_reference_a_different_reports_account(database, workbench):
    report = await create_report(database, workbench[1].account_id)
    different_account = await insert_account(database)
    with pytest.raises(sqlite3.IntegrityError):
        await write_sql(
            database, "INSERT INTO material_workspaces(id, account_id, report_id, adapter_id, contract_version) VALUES (?, ?, ?, ?, ?)",
            uuid4(), different_account, report.id, "test-adapter", report.contract_version,
        )
