# ABOUTME(en): Runs the production generation API, worker, diagnostic gate and Word renderer on SQLite.
# ABOUTME(en): Report inputs come from the synthetic fixture and model results are supplied without external calls.
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from json import loads
from uuid import UUID, uuid4
from zipfile import ZipFile

import httpx

from local_e2e_fixture import DEFAULT_INPUT_FIXTURE_PATH, load_local_e2e_fixture_recipe, synthesize_stored_report_state
from sqlite_test_support import read_row
from sustainability_desk import report_generation as generation
from sustainability_desk.accounts.local_session import LocalSessions
from sustainability_desk.api.app import create_local_app
from sustainability_desk.api.local_session import LOCAL_SESSION_PATH, SESSION_PROOF_HEADER, LoopbackAddress
from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.contract.report_revision import build_report_revision
from sustainability_desk.contract.stored_report_state import SERVER_OWNED_STATE_FIELDS, StoredReportStateV4
from sustainability_desk.llm import generate_all as block_harness
from sustainability_desk.llm.generate_module_titles import GeneratedReportModuleTitle, GeneratedReportModuleTitles
from sustainability_desk.material.agent_worker import MaterialAgentWorker
from sustainability_desk.material.intake.storage import MaterialStorageClient
from sustainability_desk.observability.stage_trace import read_stage_records
from sustainability_desk.persistence import report_generations as runs, reports
from sustainability_desk.persistence.settings import persistence_settings
from sustainability_desk.persistence.sqlite_workbench import open_sqlite_workbench
from knowledge_package_fixtures import SSE_REPORT_PROFILE_ID


async def test_local_worker_publishes_and_downloads_verified_docx(database, workbench, tmp_path, monkeypatch):
    owner = workbench[1]
    recipe = load_local_e2e_fixture_recipe(DEFAULT_INPUT_FIXTURE_PATH)
    state = synthesize_stored_report_state(recipe)
    report = await reports.create_report(
        database, owner.account_id, title="晟原合成验收",
        report_profile_id=SSE_REPORT_PROFILE_ID,
        contract_version=contract_version(recipe.knowledge_package), initial_state=state,
    )

    state = synthesize_stored_report_state(recipe, report_id=report.id)
    input_seq = await reports.put_state(
        database, owner.account_id, report.id, state.model_dump(mode="json", by_alias=True),
        base_seq=1, writes=SERVER_OWNED_STATE_FIELDS,
    )

    async def draft(block, instance_report, _n, _model_id, _observation, _policy, _evidence):
        kind = block_harness._result_kind(block)
        if kind == "table":
            return {"blockId": block.id, "kind": kind, "status": "omitted", "reason": "合成验证没有补充表格行"}
        title = block_harness._title_section_key(instance_report, block.id)
        return {
            "blockId": block.id, "kind": kind, "status": "ready", "titleSectionKey": title,
            "variants": [{"content": "公司依法开展可持续发展管理，明确相关岗位职责。", "displayTitle": "管理措施详述"}],
        }

    async def company_summary(*_args, **_kwargs):
        return "晟原是本次验收使用的合成企业。"

    async def module_titles(report_instance, **_kwargs):
        return GeneratedReportModuleTitles(modules=[
            GeneratedReportModuleTitle(reportModuleId=section.reportModuleId, displayTitle="可持续发展行动")
            for section in report_instance.sections if section.reportModuleId is not None
        ])

    monkeypatch.setattr(block_harness, "_generate_one", draft)
    monkeypatch.setattr(generation, "derive_company_business_summary", company_summary)
    monkeypatch.setattr(generation, "generate_report_module_titles", module_titles)
    monkeypatch.setattr(generation, "resolve_selected_model_id", lambda _requested: "synthetic-test")

    address = LoopbackAddress(9171)
    storage = MaterialStorageClient(persistence_settings())
    sessions = LocalSessions(owner.account_id)
    first_worker = MaterialAgentWorker(database=database, storage=storage, worker_id="before-restart")
    app = create_local_app(
        database=database, address=address, sessions=sessions, frontend_root=None, worker=first_worker,
    )
    report_url = f"/api/reports/{report.id}/generations"
    headers = {"Origin": address.origin}

    async def exchange(client, credentials):
        response = await client.post(LOCAL_SESSION_PATH, headers=headers, json={"code": credentials.issue_launch_code()})
        assert response.status_code == 204, response.text
        return headers | {SESSION_PROOF_HEADER: response.headers[SESSION_PROOF_HEADER]}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 44300)), base_url=address.origin,
    ) as client:
        proof = await exchange(client, sessions)
        request = {"base_report_state_seq": input_seq, "idempotency_key": str(uuid4())}
        created = await client.post(report_url, headers=proof, json=request)
        assert created.status_code == 202, created.text
        run = created.json()
        assert run["status"] == "queued"
        replayed = await client.post(report_url, headers=proof, json=request)
        assert replayed.status_code == 202, replayed.text
        assert replayed.json()["run_id"] == run["run_id"]

    reopened, persisted_owner = await open_sqlite_workbench(tmp_path / "workbench.sqlite3")
    assert persisted_owner.account_id == owner.account_id
    resumed_worker = MaterialAgentWorker(database=reopened, storage=storage, worker_id="after-restart")
    assert await resumed_worker.run_once()

    row = await read_row(reopened, "SELECT * FROM worker_runs WHERE id = ?", run["run_id"])
    revision = await read_row(reopened, "SELECT * FROM lightweight_report_revisions WHERE generation_run_id = ?", run["run_id"])
    assert row["status"] == "succeeded", dict(row)
    assert revision["export_blocking_issues"] == "[]", revision["export_blocking_issues"]
    audit = await runs.read_internal_audit_artifact(reopened, run_id=UUID(run["run_id"]))
    assert audit is not None
    assert audit.report_revision_id == UUID(revision["id"])
    audit_bytes = (persistence_settings().artifact_root / audit.storage_ref).read_bytes()
    assert sha256(audit_bytes).hexdigest() == audit.content_fingerprint
    with ZipFile(BytesIO(audit_bytes)) as archive:
        (trace,) = (
            entry for entry in loads(archive.read("traces/manifest.json"))["entries"]
            if entry["stage"] == "generation"
        )
        assert trace["parseStatus"] == "verified"
        assert sha256(archive.read(trace["archivePath"])).hexdigest() == trace["sha256"]
    trace_root = persistence_settings().data_dir / "observability"
    (stage_trace,) = trace_root.glob(f"*/{run['run_id']}.stages.jsonl")
    assert any(record.stageId == "generation.commit" and record.status == "succeeded"
               for record in read_stage_records(stage_trace))
    new_sessions = LocalSessions(persisted_owner.account_id)
    app = create_local_app(
        database=reopened, address=address, sessions=new_sessions, frontend_root=None, worker=resumed_worker,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 44301)), base_url=address.origin,
    ) as client:
        proof = await exchange(client, new_sessions)
        current = await client.get(report_url + "/" + run["run_id"], headers=proof)
        assert current.status_code == 200, current.text
        delivery = current.json()
        assert delivery["result_report_state_seq"] == input_seq + 1
        assert delivery["completed_block_count"] == delivery["total_block_count"]
        assert {artifact["kind"] for artifact in delivery["artifacts"]} == {"word", "review"}
        assert delivery["events"][-1]["event_type"] == "artifacts_ready"
        assert (await client.get("/api/internal/audit-artifacts", headers=proof)).status_code == 404
        private_href = f"{report_url}/{run['run_id']}/artifacts/{audit.artifact_id}/download"
        assert (await client.get(private_href, headers=proof)).status_code == 404
        for entry in delivery["artifacts"]:
            href = entry["download_href"]
            assert (await client.get(href, headers=headers)).status_code == 401
            docx = await client.get(href, headers=proof)
            assert docx.status_code == 200, docx.text if docx.status_code != 200 else ""
            assert docx.headers["content-type"].endswith("wordprocessingml.document")
            with ZipFile(BytesIO(docx.content)) as archive:
                assert archive.testzip() is None
                assert "word/document.xml" in archive.namelist()
                assert recipe.reportingEntity.encode() in archive.read("word/document.xml")
            target = await runs.artifact_download_target(
                reopened, account_id=owner.account_id, report_id=report.id,
                artifact_id=UUID(entry["artifact_id"]),
            )
            assert sha256(docx.content).hexdigest() == target.content_fingerprint

        state_url = f"/api/reports/{report.id}/state"
        saved = (await client.get(state_url, headers=proof)).json()
        paragraph = next(
            block for block in saved["state"]["generatedBlocks"].values()
            if block["state"] == "ready" and block["content"]
        )
        reviewed_text = "人工复核后更新本段的合成资料说明。"
        paragraph["content"] = [{"kind": "text", "text": reviewed_text}]
        changed = await client.put(
            state_url, headers=proof, json={"base_seq": saved["state_seq"], "state": saved["state"]},
        )
        assert changed.status_code == 200, changed.text

        preparation = await client.get(f"/api/reports/{report.id}/preparation", headers=proof)
        assert preparation.status_code == 200
        assert preparation.json()["report_update_available"]
        earlier_word = next(item for item in delivery["artifacts"] if item["kind"] == "word")
        earlier_download = await client.get(earlier_word["download_href"], headers=proof)
        with ZipFile(BytesIO(earlier_download.content)) as archive:
            assert reviewed_text.encode() not in archive.read("word/document.xml")

        current_state = (await client.get(state_url, headers=proof)).json()["state"]
        report_for_export = build_report_revision(
            StoredReportStateV4.model_validate(current_state), package=recipe.knowledge_package,
        )
        reexported = await client.post(
            "/api/export", params={"report_id": str(report.id)}, headers=proof,
            json=report_for_export.model_dump(mode="json", by_alias=True),
        )
        assert reexported.status_code == 200, reexported.text
        with ZipFile(BytesIO(reexported.content)) as archive:
            assert reviewed_text.encode() in archive.read("word/document.xml")
