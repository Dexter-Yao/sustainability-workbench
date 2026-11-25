# ABOUTME: 在线生成 API 边界测试——公开入口只保留服务端原子整节生成。
# ABOUTME: 单块、整表、单行与全文生成端点均不得重新进入产品 API。
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from sustainability_desk.api import app as api_module
from sustainability_desk.api.app import app
from sustainability_desk.api.auth import AuthenticatedUser, current_user
from sustainability_desk.runtime_environment import RuntimeEnvironment

from knowledge_package_fixtures import SSE_REPORT_PROFILE_ID


def test_only_section_generation_is_public() -> None:
    paths = {route.path for route in app.routes if hasattr(route, "path")}
    assert "/api/reports/{report_id}/sections/{section_key}/generations" in paths
    assert "/api/generate" not in paths
    assert "/api/generate-all" not in paths
    assert "/api/table/generate" not in paths
    assert "/api/table/regenerate-row" not in paths


def test_module_title_rewrite_uses_configured_default_for_execution_and_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    user = AuthenticatedUser(subject=uuid4(), email=None)
    report_id = uuid4()
    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: user)
    monkeypatch.setenv("SUSTAINABILITY_DESK_DEFAULT_MODEL_ID", "openai-compatible")
    monkeypatch.setattr(
        "sustainability_desk.runtime_environment.runtime_environment",
        lambda: RuntimeEnvironment(observability_root=tmp_path),
    )
    pool = object()
    context = SimpleNamespace(account_id=uuid4())
    summary = SimpleNamespace(report_profile_id=SSE_REPORT_PROFILE_ID)
    state = SimpleNamespace(state_seq=1, contract_version="test")
    monkeypatch.setattr(
        api_module, "_account_report_context", AsyncMock(return_value=(pool, context, summary))
    )
    monkeypatch.setattr(api_module.reports_dal, "get_state", AsyncMock(return_value=state))
    monkeypatch.setattr(api_module, "plan_report", lambda report, **_kwargs: {"report": report})
    monkeypatch.setattr(api_module, "start_generation_run_safely", AsyncMock())
    monkeypatch.setattr(api_module, "finish_generation_run_safely", AsyncMock())
    run_model = AsyncMock(side_effect=ValueError("Model in test returned no titles."))
    monkeypatch.setattr(
        "sustainability_desk.llm.generate_module_titles.generate_report_module_titles", run_model
    )

    response = TestClient(app).post(
        f"/api/reports/{report_id}/module-titles/generations",
        json={"report": {"title": "Synthetic report", "sections": []}, "base_state_seq": 1},
    )

    assert response.status_code == 422
    assert run_model.await_args.kwargs["model_id"] == "openai-compatible"
    assert run_model.await_args.kwargs["observation"].modelId == "openai-compatible"
