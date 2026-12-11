# ABOUTME(en): Verifies local model setup, write-only credentials and restart with queued work.
from __future__ import annotations

from pathlib import Path
from stat import S_IMODE
from uuid import UUID, uuid4

import httpx
import pytest

from sqlite_test_support import create_report
from sustainability_desk.accounts.local_session import LocalSessions
from sustainability_desk.api.app import create_local_app
from sustainability_desk.api.local_session import LOCAL_SESSION_PATH, SESSION_PROOF_HEADER, LoopbackAddress
from sustainability_desk.llm import model_registry
from sustainability_desk.llm.local_settings import LocalModelSettingsStore
from sustainability_desk.material.agent_worker import MaterialAgentWorker
from sustainability_desk.material.intake.storage import MaterialStorageClient
from sustainability_desk.persistence.settings import persistence_settings
from sustainability_desk.persistence.sqlite_worker_queue import WorkerRun, enqueue_worker_run

ROUTE = "/api/runtime/model-settings"
SECRET = "synthetic-api-credential"


async def test_local_settings_are_protected_and_apply_after_jobs_finish(
    workbench, tmp_path: Path, monkeypatch,
) -> None:
    database, owner = workbench
    store = LocalModelSettingsStore(tmp_path / "settings" / "models.json")
    address = LoopbackAddress(9157)
    sessions = LocalSessions(owner.account_id)
    worker = MaterialAgentWorker(
        database=database, storage=MaterialStorageClient(persistence_settings()), worker_id="test-settings",
    )
    app = create_local_app(
        database=database, address=address, sessions=sessions, frontend_root=None,
        worker=worker, model_settings_store=store,
    )
    monkeypatch.setattr(model_registry, "_local_models", {})
    monkeypatch.setattr(model_registry, "_local_default_model_id", None)
    monkeypatch.delenv(model_registry.DEFAULT_MODEL_ID_ENV, raising=False)
    report = await create_report(database, owner.account_id)
    task_id = uuid4()
    await database.write(lambda conn: enqueue_worker_run(
        conn, WorkerRun(task_id, "report_generation", owner.account_id, report.id), max_attempts=1,
    ))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 9321)), base_url=address.origin,
    ) as client:
        assert (await client.get(ROUTE)).status_code == 401
        headers = {"Origin": address.origin}
        session = await client.post(LOCAL_SESSION_PATH, headers=headers, json={"code": sessions.issue_launch_code()})
        assert session.status_code == 204
        headers[SESSION_PROOF_HEADER] = session.headers[SESSION_PROOF_HEADER]
        empty = (await client.get(ROUTE, headers=headers)).json()
        assert empty["profiles"] == []

        openai_id, qwen_id = str(uuid4()), str(uuid4())
        request = {
            "expected_revision": empty["revision"],
            "default_profile_id": openai_id,
            "profiles": [
                {"id": openai_id, "provider": "openai", "model": "gpt-5.6-luna", "api_key": SECRET},
                {"id": qwen_id, "provider": "qwen", "model": "qwen-turbo", "api_key": SECRET},
            ],
        }
        foreign = await client.put(ROUTE, headers=headers | {"Origin": "https://example.com"}, json=request)
        assert foreign.status_code == 403
        assert not store.path.exists()
        saved = await client.put(ROUTE, headers=headers, json=request)
        assert saved.status_code == 200
        assert SECRET not in saved.text
        assert all(item["has_api_key"] for item in saved.json()["profiles"])
        assert saved.json()["pending_restart"]
        assert S_IMODE(store.path.stat().st_mode) == 0o600
        assert (await store.activate_for_launch(database)).profiles == ()
        assert store.read().pending is not None

        stale = await client.put(ROUTE, headers=headers, json=request)
        assert stale.status_code == 409
        assert SECRET not in stale.text
        request["expected_revision"] = saved.json()["revision"]
        for item in request["profiles"]:
            del item["api_key"]
        request["profiles"][1]["endpoint"] = "https://example.com/v1"
        missing = await client.put(ROUTE, headers=headers, json=request)
        assert missing.status_code == 422
        assert missing.json()["detail"]["code"] == "model_settings_missing_key"
        request["profiles"][1]["endpoint"] = "https://user:secret-query@example.com/v1"
        request["profiles"][1]["api_key"] = SECRET
        invalid = await client.put(ROUTE, headers=headers, json=request)
        assert invalid.status_code == 422
        assert SECRET not in invalid.text and "secret-query" not in invalid.text

        await database.write(lambda conn: conn.execute(
            "UPDATE worker_runs SET status = 'failed', finished_at = utc_now() WHERE id = ?", (str(task_id),)
        ))
        catalog = await store.activate_for_launch(database)
        catalog.install()
        settings = (await client.get(ROUTE, headers=headers)).json()
        assert not settings["pending_restart"]
        assert len(settings["active_model_names"]) == 2
        assert settings["default_profile_id"] == openai_id
        assert catalog.profiles[0].id == UUID(openai_id)
        assert model_registry.resolve_default_model_id() == catalog.profiles[0].runtime_id
        assert model_registry.get_spec(catalog.profiles[0].runtime_id).api_surface == "responses"
        assert model_registry.get_spec(catalog.profiles[1].runtime_id).api_surface == "chat_completions"
        selectable = (await client.get("/api/reports/generation-models", headers=headers)).json()
        assert all(row.runtime_id in {model["model_id"] for model in selectable["models"]} for row in catalog.profiles)
        assert model_registry.model_api_key(catalog.profiles[0].model_spec()) == SECRET


@pytest.mark.parametrize("mode", [0o644, 0o664])
def test_private_settings_reject_reading_an_accessible_credential_file(tmp_path: Path, mode: int) -> None:
    path = tmp_path / "models.json"
    path.write_text("{}")
    path.chmod(mode)
    with pytest.raises(OSError, match="private"):
        LocalModelSettingsStore(path).read()
