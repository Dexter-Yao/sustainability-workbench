# ABOUTME(en): File-backed SQLite acceptance for fenced whole-report generation completion.
# ABOUTME(en): Uses synthetic V4 states and artifact metadata without model or network calls.
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from knowledge_package_fixtures import SSE_PACKAGE, SSE_REPORT_PROFILE_ID

from sustainability_desk.accounts.service import CapabilityDeniedError
from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.contract.new_report_state import new_report_state
from sustainability_desk.contract.stored_report_state import StoredReportStateV4
from sustainability_desk.persistence import lightweight_report_generations as generations
from sustainability_desk.persistence import material_agent_pipeline as pipeline
from sustainability_desk.persistence import material_intake
from sustainability_desk.material.mapping.snapshot import build_material_set_snapshot
from sustainability_desk.persistence.lightweight_report_generations import (
    PlannedReportRevision,
    ReportArtifactWrite,
    ReportGenerationConflictError,
    ReportGenerationLease,
    ReportGenerationLeaseError,
    ReportGenerationPersistenceError,
)
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase
from sustainability_desk.persistence.reports import create_report, get_state, put_state
from sustainability_desk.persistence.sqlite_workbench import open_sqlite_workbench
from sustainability_desk.persistence.sqlite_worker_queue import (
    WorkerRun,
    claim_worker_run,
)

_BLOCK_ID = "sm.gov_arch_overview"
_FINGERPRINT = "a" * 64
_COMPANY = "晟原测试公司"


@dataclass(frozen=True)
class Generation:
    database: SQLiteDatabase
    lease: ReportGenerationLease
    planned_revision: PlannedReportRevision
    state: StoredReportStateV4
    artifacts: tuple[ReportArtifactWrite, ...]

    async def complete(self, *, export_blocking_issues: tuple[str, ...] = ()) -> int:
        return await generations.complete_generation(
            self.database,
            lease=self.lease,
            planned_revision=self.planned_revision,
            state=self.state,
            content_fingerprint=_FINGERPRINT,
            block_results=({"blockId": _BLOCK_ID, "kind": "paragraph", "status": "ready"},),
            artifacts=self.artifacts,
            package=SSE_PACKAGE,
            export_blocking_issues=export_blocking_issues,
        )


@pytest.fixture
async def generation(tmp_path: Path) -> Generation:
    database, owner = await open_sqlite_workbench(tmp_path / "workbench.sqlite3")
    state = new_report_state(SSE_PACKAGE, today=date(2026, 11, 25))
    report = await create_report(
        database,
        owner.account_id,
        title="合成报告",
        report_type="lightweight",
        report_profile_id=SSE_REPORT_PROFILE_ID,
        data_classification="synthetic",
        contract_version=contract_version(SSE_PACKAGE),
        initial_state=state,
    )
    workspace = await material_intake.get_or_create_workspace(
        database, account_id=owner.account_id, report_id=report.id, adapter_id="test-adapter",
        contract_version=report.contract_version,
    )
    snapshot = build_material_set_snapshot(report_id=report.id, members=())
    await pipeline.store_material_set_snapshot(database, account_id=owner.account_id, workspace_id=workspace.id, snapshot=snapshot)
    run = WorkerRun(uuid4(), "report_generation", owner.account_id, report.id)
    inputs = generations.ReportGenerationInputs(
        material_set_snapshot_id=snapshot.snapshot_id,
        idempotency_key=uuid4(),
        base_report_state_seq=1,
        input_fingerprint=_FINGERPRINT,
        model_id="luna",
        expected_block_ids=(_BLOCK_ID,),
    )

    def enqueue_and_claim(connection: sqlite3.Connection) -> ReportGenerationLease:
        generations.enqueue_frozen_report_generation(connection, run, inputs, max_attempts=2)
        worker = claim_worker_run(connection, run.id, worker_id="sqlite-test", lease_seconds=600)
        assert worker is not None
        return generations.bind_report_generation_lease(connection, worker)

    lease = await database.write(enqueue_and_claim)
    planned = await generations.plan_next_revision(database, lease=lease)
    assert (lease.material_set_snapshot_id, lease.model_id) == (
        inputs.material_set_snapshot_id,
        inputs.model_id,
    )
    artifacts = (
        ReportArtifactWrite(uuid4(), "word", "报告.docx", "test/docx", "b" * 64, "local/report.docx"),
        ReportArtifactWrite(uuid4(), "review", "审阅.html", "text/html", "c" * 64, "local/review.html"),
        ReportArtifactWrite(
            uuid4(), "internal_audit", "审计.json", "application/json", "d" * 64, "local/audit.json"
        ),
    )
    next_state = state.model_copy(
        update={"fields": {**state.fields, "company_registered_name": _COMPANY}}
    )
    return Generation(database, lease, planned, next_state, artifacts)


async def _completion_rows(generation: Generation) -> tuple[str, list[sqlite3.Row], list[sqlite3.Row]]:
    def read(connection: sqlite3.Connection) -> tuple[str, list[sqlite3.Row], list[sqlite3.Row]]:
        worker = connection.execute(
            "SELECT status FROM worker_runs WHERE id = ?", (str(generation.lease.run_id),)
        ).fetchone()[0]
        revisions = connection.execute("SELECT * FROM lightweight_report_revisions").fetchall()
        artifacts = connection.execute("SELECT * FROM lightweight_report_artifacts ORDER BY kind").fetchall()
        return worker, revisions, artifacts

    return await generation.database.read(read)


async def _saved_events(generation: Generation) -> list[dict]:
    return await generation.database.read(
        lambda connection: [
            json.loads(row[0])
            for row in connection.execute("SELECT payload FROM report_events WHERE event_type = 'report_saved'")
        ]
    )


async def _assert_uncommitted(generation: Generation, *, expected_seq: int = 1) -> None:
    assert await _completion_rows(generation) == ("running", [], [])
    assert await _saved_events(generation) == []
    state = await get_state(generation.database, generation.lease.account_id, generation.lease.report_id)
    assert state.state_seq == expected_seq
    assert state.state["fields"].get("company_registered_name") != _COMPANY


async def test_completion_saves_immutable_revision_artifact_references_and_event(
    generation: Generation, tmp_path: Path
) -> None:
    assert await generation.complete() == 2
    reopened = replace(generation, database=SQLiteDatabase(tmp_path / "workbench.sqlite3"))
    worker, revisions, artifacts = await _completion_rows(reopened)
    revision, = revisions
    assert worker == "succeeded"
    assert (revision["revision"], revision["report_state_seq"]) == (1, 2)
    assert revision["id"] == str(generation.planned_revision.revision_id)
    assert revision["generation_run_id"] == str(generation.lease.run_id)
    assert revision["content_fingerprint"] == _FINGERPRINT
    assert json.loads(revision["state_payload"])["fields"]["company_registered_name"] == _COMPANY
    assert json.loads(revision["block_results"])[0]["blockId"] == _BLOCK_ID
    assert {
        (item["id"], item["kind"], item["storage_ref"], item["report_revision_id"]) for item in artifacts
    } == {
        (str(item.artifact_id), item.kind, item.storage_ref, revision["id"]) for item in generation.artifacts
    }
    state = await get_state(reopened.database, generation.lease.account_id, generation.lease.report_id)
    assert state.state_seq == 2
    assert state.state["fields"]["company_registered_name"] == _COMPANY
    assert await _saved_events(reopened) == [
        {
            "runId": str(generation.lease.run_id),
            "revisionId": revision["id"],
            "stateSeq": 2,
            "exportBlocked": False,
        }
    ]
    with pytest.raises(ReportGenerationLeaseError):
        await reopened.complete()
    assert (await _completion_rows(reopened))[1:] == (revisions, artifacts)


async def test_blocked_export_commits_report_without_artifacts(generation: Generation) -> None:
    assert await replace(generation, artifacts=()).complete(export_blocking_issues=("missing_input",)) == 2
    worker, revisions, artifacts = await _completion_rows(generation)
    assert worker == "succeeded"
    assert revisions[0]["report_state_seq"] == 2
    assert json.loads(revisions[0]["export_blocking_issues"]) == ["missing_input"]
    assert artifacts == []
    assert (await _saved_events(generation))[0]["exportBlocked"] is True


async def test_deliverable_readback_uses_owned_frozen_revision(generation: Generation) -> None:
    database = generation.database
    scope = {"account_id": generation.lease.account_id, "report_id": generation.lease.report_id}
    revision_id = generation.planned_revision.revision_id
    await generation.complete()
    edited = generation.state.model_copy(
        update={"fields": {**generation.state.fields, "company_registered_name": "人工修改"}}
    )
    assert await put_state(database, scope["account_id"], scope["report_id"], edited.model_dump(), 2) == 3

    revision = await generations.revision_state(database, **scope, revision_id=revision_id)
    assert revision.state.fields["company_registered_name"] == _COMPANY
    assert revision.report_state_seq == 2
    word = generation.artifacts[0]
    artifact = await generations.artifact_download_target(database, **scope, artifact_id=word.artifact_id)
    assert artifact.report_revision_id == revision_id
    assert artifact.content_fingerprint == word.content_fingerprint
    assert artifact.storage_ref == word.storage_ref

    with pytest.raises(ReportGenerationPersistenceError):
        await generations.artifact_download_target(
            database, **scope, artifact_id=generation.artifacts[2].artifact_id
        )
    wrong_account = scope | {"account_id": uuid4()}
    with pytest.raises(ReportGenerationPersistenceError):
        await generations.revision_state(database, **wrong_account, revision_id=revision_id)
    with pytest.raises(ReportGenerationPersistenceError):
        await generations.artifact_download_target(
            database, **wrong_account, artifact_id=word.artifact_id
        )


@pytest.mark.parametrize("field", ["input_fingerprint", "model_id", "material_set_snapshot_id", "attempt", "lease_token"])
async def test_changed_frozen_inputs_or_lease_cannot_complete(generation: Generation, field: str) -> None:
    value = {
        "input_fingerprint": "f" * 64,
        "model_id": "another-model",
        "material_set_snapshot_id": uuid4(),
        "attempt": 2,
        "lease_token": uuid4(),
    }[field]
    with pytest.raises(ReportGenerationLeaseError):
        await replace(generation, lease=replace(generation.lease, **{field: value})).complete()
    await _assert_uncommitted(generation)


async def test_expired_lease_cannot_complete(generation: Generation) -> None:
    await generation.database.write(
        lambda connection: connection.execute(
            "UPDATE worker_runs SET lease_expires_at = '2000-01-01T00:00:00.000000+00:00' WHERE id = ?",
            (str(generation.lease.run_id),),
        ).rowcount
    )
    with pytest.raises(ReportGenerationLeaseError):
        await generation.complete()
    await _assert_uncommitted(generation)


async def test_stale_report_state_rolls_back_a_valid_worker_lease(generation: Generation) -> None:
    await generation.database.write(
        lambda connection: connection.execute(
            "UPDATE report_states SET state_seq = 2 WHERE report_id = ?",
            (str(generation.lease.report_id),),
        ).rowcount
    )
    with pytest.raises(ReportGenerationConflictError):
        await generation.complete()
    await _assert_uncommitted(generation, expected_seq=2)


async def test_current_account_access_is_required(generation: Generation) -> None:
    await generation.database.write(
        lambda connection: connection.execute(
            "UPDATE accounts SET status = 'suspended' WHERE id = ?",
            (str(generation.lease.account_id),),
        ).rowcount
    )
    with pytest.raises(CapabilityDeniedError):
        await generation.complete()
    assert await _completion_rows(generation) == ("running", [], [])
    assert await _saved_events(generation) == []


async def test_partial_delivery_and_blocked_delivery_with_artifacts_are_rejected(generation: Generation) -> None:
    with pytest.raises(ValueError, match="三类交付物"):
        await replace(generation, artifacts=generation.artifacts[:1]).complete()
    with pytest.raises(ValueError, match="不得携带交付物"):
        await generation.complete(export_blocking_issues=("missing_input",))
    await _assert_uncommitted(generation)


async def test_late_artifact_insert_failure_rolls_back_every_write(generation: Generation) -> None:
    await generation.database.write(
        lambda connection: connection.execute(
            """
            CREATE TRIGGER reject_final_artifact BEFORE INSERT ON lightweight_report_artifacts
            WHEN NEW.kind = 'internal_audit'
            BEGIN
                SELECT RAISE(ABORT, 'synthetic artifact failure');
            END
            """
        ).rowcount
    )
    with pytest.raises(sqlite3.IntegrityError, match="synthetic artifact failure"):
        await generation.complete()
    await _assert_uncommitted(generation)
