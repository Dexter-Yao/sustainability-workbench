# ABOUTME(en): Shared real-file SQLite fixtures and a route-only app for HTTP unit tests.
from __future__ import annotations

import sqlite3
from uuid import UUID, uuid4

from fastapi import FastAPI

from sustainability_desk.api.app import include_product_routes
from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.contract.new_report_state import new_report_state
from sustainability_desk.material.intake.models import (
    MaterialSource, MaterialWorkspace, ReportMaterialBinding, UserFileDeclaration, ValidatedMaterialFile,
)
from sustainability_desk.persistence import material_intake, reports
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase, execute, fetch_all, fetch_one, fetch_value
from knowledge_package_fixtures import SSE_PACKAGE, SSE_REPORT_PROFILE_ID


def make_unit_app() -> FastAPI:
    """Build the product routes alone for tests that inject dependencies."""
    app = FastAPI()
    include_product_routes(app)
    return app


app = make_unit_app()


async def insert_account(database: SQLiteDatabase) -> UUID:
    """Create a second synthetic principal to exercise cross-account checks."""
    account_id = uuid4()

    def write(connection: sqlite3.Connection) -> None:
        execute(
            connection, "INSERT INTO accounts(id, registered_at, last_active_at) VALUES (?, utc_now(), utc_now())",
            account_id,
        )
        execute(
            connection,
            "INSERT INTO account_entitlement_grants(id, account_id, profile_id, starts_at) VALUES (?, ?, ?, utc_now())",
            uuid4(), account_id, "local_single_user@1",
        )

    await database.write(write)
    return account_id


async def create_report(database: SQLiteDatabase, account_id: UUID) -> reports.ReportSummary:
    """Create a synthetic report through the real repository."""
    return await reports.create_report(
        database, account_id, title="合成报告", report_type="lightweight",
        report_profile_id=SSE_REPORT_PROFILE_ID, data_classification="synthetic",
        contract_version=contract_version(SSE_PACKAGE), initial_state=new_report_state(SSE_PACKAGE),
    )


async def reserve_file(
    database: SQLiteDatabase,
    account_id: UUID,
    report: reports.ReportSummary,
    file: ValidatedMaterialFile,
    declaration: UserFileDeclaration,
) -> tuple[MaterialWorkspace, MaterialSource, ReportMaterialBinding]:
    """Create a synthetic file registration through the actual intake repository."""
    workspace = await material_intake.get_or_create_workspace(
        database, account_id=account_id, report_id=report.id, adapter_id="simplified-report-input@2",
        contract_version=report.contract_version,
    )
    source, binding, reused = await material_intake.reserve_report_file_upload(
        database, account_id=account_id, workspace_id=workspace.id, source_label=file.filename,
        object_path=f"synthetic/{file.filename}", file=file, declaration=declaration, max_files_per_report=30,
    )
    assert not reused
    return workspace, source, binding


async def read_row(database: SQLiteDatabase, sql: str, *arguments: object) -> sqlite3.Row | None:
    """Read a native SQLite row for independent assertions."""
    return await database.read(lambda connection: fetch_one(connection, sql, *arguments))


async def read_rows(database: SQLiteDatabase, sql: str, *arguments: object) -> list[sqlite3.Row]:
    """Read native SQLite rows for independent assertions."""
    return await database.read(lambda connection: fetch_all(connection, sql, *arguments))


async def read_value(database: SQLiteDatabase, sql: str, *arguments: object) -> object:
    """Read a native SQLite scalar for independent assertions."""
    return await database.read(lambda connection: fetch_value(connection, sql, *arguments))


async def write_sql(database: SQLiteDatabase, sql: str, *arguments: object) -> None:
    """Write test setup data in a real SQLite transaction."""
    await database.write(lambda connection: execute(connection, sql, *arguments).rowcount)
