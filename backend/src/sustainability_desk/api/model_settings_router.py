# ABOUTME(en): Authenticated standalone model setup API with a write-only credential field.
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from sustainability_desk.api.auth import CurrentUser
from sustainability_desk.contract.api_error import api_error
from sustainability_desk.llm.local_settings import (
    PRESETS,
    LocalModelSettings,
    LocalModelSettingsStore,
    MissingModelCredential,
    ModelSettingsConflict,
    ModelSettingsUpdate,
    ProviderId,
)

router = APIRouter(prefix="/api/runtime/model-settings", tags=["local-model-settings"])


class ModelProfileView(BaseModel):
    """Editable profile metadata and credential presence."""

    id: UUID
    provider: ProviderId
    model: str
    endpoint: str
    has_api_key: bool


class ModelSettingsView(BaseModel):
    """The profile set saved on disk and labels for the currently active models."""

    revision: UUID
    profiles: list[ModelProfileView]
    default_profile_id: UUID | None
    pending_restart: bool
    presets: dict[ProviderId, str]
    active_model_names: dict[str, str]


def _store(request: Request) -> LocalModelSettingsStore:
    store = getattr(request.app.state, "model_settings_store", None)
    if store is None:
        raise api_error(status_code=503, code="model_settings_unavailable", message="无法读取本机模型设置。")
    return store


def _view(settings: LocalModelSettings) -> ModelSettingsView:
    saved = settings.editable
    return ModelSettingsView(
        revision=saved.revision,
        profiles=[
            ModelProfileView(id=row.id, provider=row.provider, model=row.model, endpoint=row.endpoint, has_api_key=True)
            for row in saved.profiles
        ],
        default_profile_id=saved.default_profile_id,
        pending_restart=settings.pending is not None,
        presets={provider: preset.endpoint for provider, preset in PRESETS.items()},
        active_model_names={row.runtime_id: row.model for row in settings.active.profiles},
    )


@router.get("", response_model=ModelSettingsView)
def get_model_settings(request: Request, _user: CurrentUser) -> ModelSettingsView:
    """Read the local profile list for the active session."""
    try:
        return _view(_store(request).read())
    except OSError:
        raise api_error(status_code=503, code="model_settings_unavailable", message="无法读取本机模型设置。") from None


@router.put("", response_model=ModelSettingsView)
async def put_model_settings(request: Request, _user: CurrentUser) -> ModelSettingsView:
    """Stage a profile catalog without returning submitted credentials in validation errors."""
    try:
        body = await request.body()
        if len(body) > 131_072:
            raise ValueError("Model settings exceed the request limit")
        edit = ModelSettingsUpdate.model_validate_json(body)
    except ValueError:
        raise api_error(status_code=422, code="model_settings_invalid", message="请检查服务地址、模型和默认配置。") from None

    try:
        settings = await run_in_threadpool(_store(request).stage, edit)
        return _view(settings)
    except ModelSettingsConflict:
        raise api_error(status_code=409, code="model_settings_conflict", message="设置已更新，请重新打开模型设置。") from None
    except MissingModelCredential:
        raise api_error(status_code=422, code="model_settings_missing_key", message="请为新配置或改过地址的配置输入 API Key。") from None
    except OSError:
        raise api_error(status_code=503, code="model_settings_unavailable", message="无法保存本机模型设置。") from None
