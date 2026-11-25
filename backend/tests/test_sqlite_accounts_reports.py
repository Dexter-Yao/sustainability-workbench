# ABOUTME(en): File-backed acceptance tests for the standalone SQLite account and report stores.
# ABOUTME(en): Uses only synthetic state, with no HTTP service or model calls.
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import date
from functools import partial
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from knowledge_package_fixtures import SSE_PACKAGE, SSE_REPORT_PROFILE_ID
from sustainability_desk.accounts.service import (
    AccountEntitlementError,
    CapabilityDeniedError,
)
from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.contract.new_report_state import new_report_state
from sustainability_desk.contract.stored_report_state import StoredReportStateV4
from sustainability_desk.persistence import sqlite_accounts as accounts
from sustainability_desk.persistence import reports
from sustainability_desk.persistence.reports import (
    ActiveReportLimitError,
    ReportNotFoundError,
    ReportProfileMismatchError,
    ReportSummary,
    StateConflictError,
)
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase


def _initialize(connection: sqlite3.Connection) -> None:
    accounts.initialize_accounts(connection)
    reports.initialize_reports(connection)


@pytest.fixture
async def database(tmp_path: Path) -> SQLiteDatabase:
    database = SQLiteDatabase(tmp_path / "workbench.sqlite3")
    await database.write(_initialize)
    return database


async def _create_report(database: SQLiteDatabase, account_id: UUID) -> ReportSummary:
    return await reports.create_report(
        database,
        account_id,
        title="合成报告",
        report_type="lightweight",
        report_profile_id=SSE_REPORT_PROFILE_ID,
        data_classification="synthetic",
        contract_version=contract_version(SSE_PACKAGE),
        initial_state=new_report_state(SSE_PACKAGE, today=date(2026, 11, 25)),
    )


async def _events(
    database: SQLiteDatabase, report_id: UUID
) -> list[tuple[str, str, dict[str, object]]]:
    def read(
        connection: sqlite3.Connection,
    ) -> list[tuple[str, str, dict[str, object]]]:
        return [
            (row["actor"], row["event_type"], json.loads(row["payload"]))
            for row in connection.execute(
                "SELECT actor, event_type, payload FROM report_events WHERE report_id = ? ORDER BY id",
                (str(report_id),),
            )
        ]

    return await database.read(read)


async def test_empty_database_bootstraps_one_owner_and_reopens_a_report(
    tmp_path: Path, database: SQLiteDatabase
) -> None:
    owner, parallel_owner = await asyncio.gather(
        accounts.ensure_local_owner(database), accounts.ensure_local_owner(database)
    )
    assert owner.account_id == parallel_owner.account_id
    assert owner.grant_id == parallel_owner.grant_id
    assert owner.api_projection()["account"]["email"] is None
    assert owner.profile_id == "local_single_user@1"
    assert owner.capabilities()["can_create_report"] is True
    assert owner.capabilities()["active_report_limit"] == 20

    assert await accounts.set_onboarding_seen(
        database, owner.account_id, ["sources", "start", "start"]
    ) == ["sources", "start"]
    summary = await _create_report(database, owner.account_id)
    reopened = SQLiteDatabase(tmp_path / "workbench.sqlite3")
    await reopened.write(_initialize)
    restored = await accounts.ensure_local_owner(reopened)
    assert restored.account_id == owner.account_id
    assert restored.grant_id == owner.grant_id
    assert restored.onboarding_seen == ("sources", "start")
    assert await reports.list_reports(reopened, owner.account_id) == [summary]

    state = await reports.get_state(reopened, owner.account_id, summary.id)
    assert (state.report_id, state.state_seq, state.contract_version) == (
        summary.id,
        1,
        summary.contract_version,
    )
    assert state.state["version"] == 4
    assert state.state["fields"]["reporting_year"] == "2025"
    assert await _events(reopened, summary.id) == [
        (
            "user",
            "report_created",
            {
                "contractVersion": summary.contract_version,
                "profileId": "local_single_user@1",
                "reportType": "lightweight",
                "reportProfileId": SSE_REPORT_PROFILE_ID,
                "dataClassification": "synthetic",
            },
        )
    ]


async def test_a_different_valid_account_cannot_access_or_archive_the_report(
    database: SQLiteDatabase,
) -> None:
    owner = await accounts.ensure_local_owner(database)
    summary = await _create_report(database, owner.account_id)
    other_id = uuid4()

    def seed_other(connection: sqlite3.Connection) -> None:
        started = owner.registered_at.isoformat(timespec="microseconds")
        connection.execute(
            "INSERT INTO accounts (id, registered_at, last_active_at) VALUES (?, ?, ?)",
            (str(other_id), started, started),
        )
        connection.execute(
            "INSERT INTO account_entitlement_grants (id, account_id, profile_id, starts_at) VALUES (?, ?, ?, ?)",
            (str(uuid4()), str(other_id), owner.profile_id, started),
        )

    await database.write(seed_other)
    assert await reports.list_reports(database, other_id) == []
    for read in (reports.read_report_summary, reports.read_lightweight_v4_state):
        with pytest.raises(ReportNotFoundError):
            await database.read(
                partial(read, account_id=other_id, report_id=summary.id)
            )
    with pytest.raises(ReportNotFoundError):
        await reports.put_state(database, other_id, summary.id, {"version": 4}, 1)
    with pytest.raises(ReportNotFoundError):
        await database.write(
            partial(reports.mark_report_archived, account_id=other_id, report_id=summary.id)
        )

    await database.write(
        partial(
            reports.mark_report_archived, account_id=owner.account_id, report_id=summary.id
        )
    )
    assert (await reports.list_reports(database, owner.account_id))[
        0
    ].status == "archived"
    with pytest.raises(ReportNotFoundError):
        await reports.get_state(database, owner.account_id, summary.id)
    assert [event[1] for event in await _events(database, summary.id)] == [
        "report_created",
        "report_archived",
    ]


async def test_competing_saves_commit_one_version_and_one_event(
    database: SQLiteDatabase,
) -> None:
    owner = await accounts.ensure_local_owner(database)
    summary = await _create_report(database, owner.account_id)
    companies = ("合成企业甲", "合成企业乙")
    results = await asyncio.gather(
        *(
            reports.put_state(
                database,
                owner.account_id,
                summary.id,
                {
                    "version": 4,
                    "fields": {"company_registered_name": f" {company} "},
                },
                1,
            )
            for company in companies
        ),
        return_exceptions=True,
    )
    assert results.count(2) == 1
    winner = companies[results.index(2)]
    conflict = next(
        result for result in results if isinstance(result, StateConflictError)
    )
    assert conflict.current is not None and conflict.current.state_seq == 2
    assert conflict.current.state.fields["company_registered_name"] == f" {winner} "
    saved = await reports.get_state(database, owner.account_id, summary.id)
    assert saved.state_seq == 2
    assert saved.state["fields"]["company_registered_name"] == f" {winner} "
    assert (await reports.list_reports(database, owner.account_id))[
        0
    ].company_registered_name == winner
    assert (await _events(database, summary.id))[1:] == [
        ("user", "state_saved", {"stateSeq": 2})
    ]


async def test_failed_audit_insert_rolls_back_state_and_report_timestamp(
    database: SQLiteDatabase,
) -> None:
    owner = await accounts.ensure_local_owner(database)
    summary = await _create_report(database, owner.account_id)
    before = await reports.get_state(database, owner.account_id, summary.id)

    def reject_save_event(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TRIGGER reject_state_saved BEFORE INSERT ON report_events
            WHEN NEW.event_type = 'state_saved'
            BEGIN SELECT RAISE(ABORT, 'synthetic audit failure'); END
            """
        )

    await database.write(reject_save_event)
    with pytest.raises(sqlite3.IntegrityError, match="synthetic audit failure"):
        await reports.put_state(
            database,
            owner.account_id,
            summary.id,
            {
                "version": 4,
                "fields": {"company_registered_name": "合成企业"},
            },
            1,
        )
    assert await reports.get_state(database, owner.account_id, summary.id) == before
    assert await reports.list_reports(database, owner.account_id) == [summary]
    assert [event[1] for event in await _events(database, summary.id)] == [
        "report_created"
    ]


async def test_worker_can_compose_state_update_and_event_in_its_transaction(
    database: SQLiteDatabase,
) -> None:
    owner = await accounts.ensure_local_owner(database)
    summary = await _create_report(database, owner.account_id)

    def complete(connection: sqlite3.Connection) -> None:
        current = reports.read_lightweight_v4_state(
            connection, owner.account_id, summary.id
        )
        updated = StoredReportStateV4.model_validate(
            {
                **current.state.model_dump(mode="json", by_alias=True),
                "fields": {"company_registered_name": "合成企业"},
            }
        )
        assert (
            reports.compare_and_set_report_state(connection, summary.id, 0, updated)
            is None
        )
        assert (
            reports.compare_and_set_report_state(
                connection, summary.id, current.state_seq, updated
            )
            == 2
        )
        reports.append_report_event(
            connection,
            summary.id,
            actor="llm",
            event_type="section_generation_succeeded",
        )

    await database.write(complete)
    saved = await reports.get_state(database, owner.account_id, summary.id)
    assert saved.state_seq == 2
    assert saved.state["fields"]["company_registered_name"] == "合成企业"
    assert (await _events(database, summary.id))[1:] == [
        ("llm", "section_generation_succeeded", {})
    ]


async def test_state_save_uses_authoritative_fields_before_transform_and_validation(
    database: SQLiteDatabase,
) -> None:
    owner = await accounts.ensure_local_owner(database)
    summary = await _create_report(database, owner.account_id)
    new_seq = await reports.put_state(
        database,
        owner.account_id,
        summary.id,
        {"version": 4, "meta": {"primaryInputMode": "questions"}},
        1,
        writes=frozenset({"meta.primaryInputMode"}),
    )

    def transform(state: StoredReportStateV4) -> StoredReportStateV4:
        assert state.meta is not None and state.meta.primaryInputMode == "questions"
        return state.model_copy(
            update={"fields": {"company_registered_name": "合成企业"}}
        )

    def validate(state: StoredReportStateV4) -> None:
        assert state.fields["company_registered_name"] == "合成企业"
        raise ValueError("synthetic scope violation")

    with pytest.raises(ValueError, match="synthetic scope violation"):
        await reports.put_state(
            database,
            owner.account_id,
            summary.id,
            {"version": 4},
            new_seq,
            transform=transform,
            validate=validate,
        )
    saved = await reports.get_state(database, owner.account_id, summary.id)
    assert saved.state_seq == 2
    assert saved.state["meta"]["primaryInputMode"] == "questions"
    assert saved.state["fields"] == {}


async def test_reads_reject_a_stored_state_outside_the_v4_contract(
    database: SQLiteDatabase,
) -> None:
    owner = await accounts.ensure_local_owner(database)
    summary = await _create_report(database, owner.account_id)

    def store_retired_state(connection: sqlite3.Connection) -> None:
        connection.execute("UPDATE report_states SET state = ?", ('{"version":3}',))

    await database.write(store_retired_state)
    with pytest.raises(ReportProfileMismatchError):
        await reports.get_state(database, owner.account_id, summary.id)


async def test_expired_and_missing_grants_preserve_existing_entitlement_rules(
    database: SQLiteDatabase,
) -> None:
    owner = await accounts.ensure_local_owner(database)
    summary = await _create_report(database, owner.account_id)

    def expire_grant(connection: sqlite3.Connection) -> None:
        connection.execute(
            "UPDATE account_entitlement_grants SET starts_at = ?, ends_at = ? WHERE id = ?",
            (
                "2020-01-01T00:00:00.000000+00:00",
                "2020-01-02T00:00:00.000000+00:00",
                str(owner.grant_id),
            ),
        )

    await database.write(expire_grant)
    restored = await accounts.ensure_local_owner(database)
    assert restored.expired and restored.can_edit_existing
    assert (
        await reports.put_state(
            database, owner.account_id, summary.id, {"version": 4}, 1
        )
        == 2
    )
    with pytest.raises(CapabilityDeniedError):
        await _create_report(database, owner.account_id)

    def end_grant(connection: sqlite3.Connection) -> None:
        connection.execute(
            "UPDATE account_entitlement_grants SET ended_at = ends_at WHERE id = ?",
            (str(owner.grant_id),),
        )

    await database.write(end_grant)
    with pytest.raises(AccountEntitlementError):
        await accounts.ensure_local_owner(database)
    with pytest.raises(AccountEntitlementError):
        await reports.get_state(database, owner.account_id, summary.id)


@pytest.mark.parametrize(
    ("status", "starts_at"),
    [("suspended", "2020-01-01T00:00:00.000000+00:00"), ("active", "2999-01-01T00:00:00.000000+00:00")],
)
async def test_edit_restriction_does_not_remove_owned_report_read_access(
    database: SQLiteDatabase, status: str, starts_at: str
) -> None:
    owner = await accounts.ensure_local_owner(database)
    summary = await _create_report(database, owner.account_id)

    def restrict_edits(connection: sqlite3.Connection) -> None:
        connection.execute("UPDATE accounts SET status = ? WHERE id = ?", (status, str(owner.account_id)))
        connection.execute(
            "UPDATE account_entitlement_grants SET starts_at = ? WHERE id = ?",
            (starts_at, str(owner.grant_id)),
        )

    await database.write(restrict_edits)
    assert [item.id for item in await reports.list_reports(database, owner.account_id)] == [summary.id]
    assert (await database.read(partial(reports.read_report_summary, account_id=owner.account_id, report_id=summary.id))).id == summary.id
    assert (await reports.get_state(database, owner.account_id, summary.id)).state_seq == 1
    with pytest.raises(CapabilityDeniedError):
        await reports.put_state(database, owner.account_id, summary.id, {"version": 4}, 1)


async def test_competing_creates_cannot_exceed_active_report_limit(
    database: SQLiteDatabase,
) -> None:
    owner = await accounts.ensure_local_owner(database)
    initial = [await _create_report(database, owner.account_id) for _ in range(19)]
    results = await asyncio.gather(
        _create_report(database, owner.account_id),
        _create_report(database, owner.account_id),
        return_exceptions=True,
    )
    assert sum(isinstance(result, ReportSummary) for result in results) == 1
    assert sum(isinstance(result, ActiveReportLimitError) for result in results) == 1

    await database.write(
        partial(
            reports.mark_report_archived, account_id=owner.account_id, report_id=initial[0].id
        )
    )
    await _create_report(database, owner.account_id)
    assert [
        item.status for item in await reports.list_reports(database, owner.account_id)
    ] == ["active"] * 20 + ["archived"]
