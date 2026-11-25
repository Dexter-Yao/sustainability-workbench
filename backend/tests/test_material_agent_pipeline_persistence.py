# ABOUTME(en): Verifies typed material runs, attempt recovery and mapping decisions on the real SQLite schema.
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from sqlite_test_support import create_report, read_row, read_rows, write_sql
from sustainability_desk.accounts.local_session import LocalSessions
from sustainability_desk.api.app import create_local_app
from sustainability_desk.api.local_session import LOCAL_SESSION_PATH, SESSION_PROOF_HEADER, LoopbackAddress
from sustainability_desk.material.agent_worker import MaterialAgentWorker
from sustainability_desk.material.intake.storage import MaterialStorageClient
from sustainability_desk.material.intake.file_agent_contract import FileAgentRunResult, FileAgentRunReceipt, FileAgentTraceEvent
from sustainability_desk.material.mapping.decisions import BlockMaterialDecision, ValidatedMappingResult
from sustainability_desk.material.mapping.scope import MappingBlockTask, MappingScopeDefinition
from sustainability_desk.material.mapping.snapshot import MaterialSetMember, build_frozen_mapping_plan, build_material_set_snapshot
from sustainability_desk.persistence import material_agent_pipeline as pipeline
from sustainability_desk.persistence import material_intake
from sustainability_desk.persistence import lightweight_report_generations as generations
from sustainability_desk.persistence.settings import persistence_settings
from sustainability_desk.persistence.sqlite_workbench import open_sqlite_workbench


@pytest.fixture
async def confirmed_file(database, workbench):
    owner = workbench[1]
    report = await create_report(database, owner.account_id)
    settings = persistence_settings()
    storage = MaterialStorageClient(settings)
    sessions = LocalSessions(owner.account_id)
    address = LoopbackAddress(9141)
    worker = MaterialAgentWorker(database=database, storage=storage, worker_id="synthetic-test")
    app = create_local_app(database=database, address=address, sessions=sessions, frontend_root=None, worker=worker)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 48000))
    corpus = Path(__file__).parent / "fixtures/local_e2e/shengyuan/materials_docx/公司简介.docx"
    async with httpx.AsyncClient(transport=transport, base_url=address.origin) as client:
        origin = {"Origin": address.origin}
        exchange = await client.post(LOCAL_SESSION_PATH, headers=origin, json={"code": sessions.issue_launch_code()})
        assert exchange.status_code == 204
        headers = origin | {SESSION_PROOF_HEADER: exchange.headers[SESSION_PROOF_HEADER]}
        endpoint = f"/api/reports/{report.id}/file-intake"
        request = {
            "files": [("files", (corpus.name, corpus.read_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
            "data": {"declarations": json.dumps([{
                "description": "公司提交的基础资料和合成公司简介。",
                "role": "semantic_material", "topic_tags": ["company_and_report_basics"],
            }])},
        }
        response = await client.post(endpoint + "/files", headers=headers, **request)
        assert response.status_code == 201, response.text
        assert response.json()["active_file_count"] == 1
        assert response.json()["material_set_confirmation"]["status"] == "required"
        assert (await client.get(endpoint, headers=origin)).status_code == 401

        # A crash after publishing the bytes can leave an upload registration unfinished.
        await write_sql(database, "UPDATE material_sources SET status = 'uploading' WHERE account_id = ?", owner.account_id)
        retried = await client.post(endpoint + "/files", headers=headers, **request)
        assert retried.status_code == 201, retried.text
        assert retried.json()["active_file_count"] == 1
        source = await read_row(database, "SELECT id, status, object_path, sha256 FROM material_sources")
        assert source["status"] == "ready"
        assert await storage.download(source["object_path"]) == corpus.read_bytes()

        confirmed = await client.post(endpoint + "/confirm", headers=headers)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["material_set_confirmation"]["status"] == "confirmed"
        again = await client.post(endpoint + "/confirm", headers=headers)
        assert again.status_code == 200, again.text
        runs = await read_rows(database, "SELECT id FROM worker_runs WHERE kind = 'file_agent'")
        assert len(runs) == 1
    return report, source


async def test_confirmed_original_is_recovered_under_a_new_lease(database, confirmed_file, tmp_path):
    report, source = confirmed_file
    lease = await pipeline.claim_file_agent_run(database, worker_id="first", report_id=report.id)
    assert lease is not None
    assert lease.context.source_revision.source_id == source["id"]
    assert lease.context.source_revision.source_sha256 == source["sha256"]
    assert lease.context.declaration.description == "公司提交的基础资料和合成公司简介。"
    await write_sql(
        database, "UPDATE worker_runs SET lease_expires_at = ? WHERE id = ?",
        "2000-01-01T00:00:00.000000+00:00", lease.run_id,
    )

    reopened, _ = await open_sqlite_workbench(tmp_path / "workbench.sqlite3")
    await generations.recover_worker_runs(reopened)
    replacement = await pipeline.claim_file_agent_run(reopened, worker_id="after-restart", report_id=report.id)
    assert replacement is not None
    assert replacement.run_id == lease.run_id and replacement.attempt == 2
    assert replacement.lease_token != lease.lease_token
    with pytest.raises(pipeline.MaterialAgentPipelineLeaseError):
        await pipeline.finish_file_agent_run(
            reopened, run_id=lease.run_id, lease_token=lease.lease_token,
            result=_failed_file_result(run_id=lease.run_id, attempt=lease.attempt, context=lease.context),
        )

    await pipeline.finish_file_agent_run(
        reopened, run_id=replacement.run_id, lease_token=replacement.lease_token,
        result=_failed_file_result(run_id=replacement.run_id, attempt=2, context=replacement.context),
        retryable_failure=True,
    )
    last = await pipeline.claim_file_agent_run(reopened, worker_id="last", report_id=report.id)
    assert last is not None and last.attempt == 3
    await pipeline.finish_file_agent_run(
        reopened, run_id=last.run_id, lease_token=last.lease_token,
        result=_failed_file_result(run_id=last.run_id, attempt=last.attempt, context=last.context),
        retryable_failure=True,
    )
    status = await read_row(reopened, "SELECT status, failure_code FROM worker_runs")
    assert tuple(status) == ("failed", "UnexpectedModelBehavior")


async def test_mapping_completion_persists_ordered_decisions(database, workbench):
    account_id = workbench[1].account_id
    report = await create_report(database, account_id)
    workspace = await material_intake.get_or_create_workspace(
        database, account_id=account_id, report_id=report.id, adapter_id="test", contract_version=report.contract_version,
    )
    scope = MappingScopeDefinition(
        scope_id="report-section:climate", scope_kind="esg_topic", title="气候", report_section_id="climate",
        block_tasks=(MappingBlockTask(
            block_id="block/climate", title="治理", semantic_task="说明治理", absence_behavior="generate_context_only",
        ),),
    )
    dossier_id = uuid4()
    member = MaterialSetMember(
        binding_id=uuid4(), dossier_id=dossier_id, source_id=uuid4(),
        source_sha256="a" * 64, declaration_revision=1, dossier_fingerprint="b" * 64,
    )
    snapshot = build_material_set_snapshot(
        report_id=report.id, members=(member,),
        mapping_plan=build_frozen_mapping_plan(candidate_dossier_ids=(dossier_id,), routed_scopes=((scope, (dossier_id,)),)),
    )
    await pipeline.store_material_set_snapshot(database, account_id=account_id, workspace_id=workspace.id, snapshot=snapshot)
    queued = await pipeline.enqueue_mapping_run(
        database, run_id=uuid4(), account_id=account_id, report_id=report.id, workspace_id=workspace.id,
        snapshot_id=snapshot.snapshot_id, scope=scope, dossier_ids=(dossier_id,),
        input_fingerprint="c" * 64, idempotency_key="mapping:test", mapping_policy_id="test", harness_version="test",
    )
    first = await pipeline.claim_mapping_run(database, worker_id="mapping")
    assert first is not None and first.run_id == queued.run_id
    with pytest.raises(ValueError, match="needs_attention"):
        await pipeline.fail_mapping_run(
            database, run_id=first.run_id, lease_token=first.lease_token, failure_code="needs_input",
            receipt={}, needs_attention=True, retryable_failure=True,
        )
    await pipeline.fail_mapping_run(
        database, run_id=first.run_id, lease_token=first.lease_token, failure_code="transient",
        receipt={"failureType": "transient"}, retryable_failure=True,
    )
    lease = await pipeline.claim_mapping_run(database, worker_id="mapping")
    assert lease is not None and lease.attempt == 2
    materials = (uuid4(), uuid4())
    result = ValidatedMappingResult(
        scope_id=scope.scope_id,
        block_decisions=(BlockMaterialDecision(
            scope_id=scope.scope_id, block_id="block/climate", disposition="supported",
            material_ids=materials, reason="资料直接支持。",
        ),),
    )
    await pipeline.finish_mapping_run(
        database, run_id=lease.run_id, lease_token=lease.lease_token, result=result, receipt={"observationRunId": "trace"},
    )
    decisions = await read_rows(database, "SELECT material_id FROM block_material_decision_materials ORDER BY ordinal")
    assert tuple(row["material_id"] for row in decisions) == materials
    assert await pipeline.current_mapping_results(
        database, account_id=account_id, report_id=report.id, snapshot_id=snapshot.snapshot_id,
    ) == (result,)


def _failed_file_result(*, run_id, attempt, context, failure_code="UnexpectedModelBehavior"):
    now = datetime.now(timezone.utc)
    return FileAgentRunResult(
        status="failed", dossier=None, checkpoint=None,
        receipt=FileAgentRunReceipt(
            run_id=run_id, attempt=attempt, status="failed",
            source_revision=context.source_revision, started_at=now, finished_at=now,
            tool_receipts=(),
            trace_events=(FileAgentTraceEvent(sequence=1, occurred_at=now, event_type="run_failed", detail_code=failure_code),),
            failure_code=failure_code,
        ),
    )
