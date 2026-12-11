# ABOUTME(en): Owns the standalone user's model profiles and their private on-disk credentials.
# ABOUTME(en): A launcher activates a saved catalog only when existing model jobs can safely finish.
from __future__ import annotations

import fcntl
import os
import sqlite3
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_serializer, field_validator, model_validator

from sustainability_desk.llm.model_registry import ModelSpec, Provider, install_local_model_catalog
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase

ProviderId = Literal["openai", "qwen", "doubao", "zhipu", "deepseek", "nebius", "custom"]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


@dataclass(frozen=True)
class ProviderPreset:
    """A public provider endpoint and its Pydantic AI calling surface."""

    endpoint: str
    api: Provider = Provider.OPENAI_COMPAT
    tool_choice_required: bool = True


PRESETS: dict[ProviderId, ProviderPreset] = {
    "openai": ProviderPreset("https://api.openai.com/v1", Provider.OPENAI),
    "qwen": ProviderPreset("https://dashscope.aliyuncs.com/compatible-mode/v1", tool_choice_required=False),
    "doubao": ProviderPreset("https://ark.cn-beijing.volces.com/api/v3", tool_choice_required=False),
    "zhipu": ProviderPreset("https://open.bigmodel.cn/api/paas/v4"),
    "deepseek": ProviderPreset("https://api.deepseek.com/v1", tool_choice_required=False),
    "nebius": ProviderPreset("https://api.tokenfactory.nebius.com/v1", tool_choice_required=False),
    "custom": ProviderPreset("", tool_choice_required=False),
}


class SettingsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ModelProfileInput(SettingsModel):
    """Fields supplied by the local settings form, with a write-only credential."""

    id: UUID
    provider: ProviderId
    model: NonBlank
    endpoint: str = Field(default="", max_length=1000)
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=4096)

    @model_validator(mode="after")
    def validate_endpoint(self) -> ModelProfileInput:
        endpoint = (self.endpoint.strip() or PRESETS[self.provider].endpoint).rstrip("/")
        if any(char.isspace() for char in endpoint):
            raise ValueError("The service URL cannot contain whitespace")
        parsed = urlsplit(endpoint)
        is_loopback_http = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if not (parsed.scheme == "https" or is_loopback_http) or not parsed.hostname:
            raise ValueError("Use an HTTPS or loopback HTTP service URL")
        if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
            raise ValueError("The service URL cannot include credentials, a query, or a fragment")
        _ = parsed.port
        self.endpoint = endpoint
        return self

    @field_validator("api_key")
    @classmethod
    def validate_credential(cls, credential: SecretStr | None) -> SecretStr | None:
        if credential is None:
            return None
        value = credential.get_secret_value().strip()
        if not value or any(char.isspace() for char in value):
            raise ValueError("Enter one API key without whitespace")
        return SecretStr(value)

    @property
    def runtime_id(self) -> str:
        """Identify a model and its service across worker restarts."""
        binding = sha256(f"{self.provider}\n{self.endpoint}\n{self.model}".encode()).hexdigest()[:12]
        return f"local-{self.id.hex}-{binding}"


class StoredModelProfile(ModelProfileInput):
    api_key: SecretStr = Field(min_length=1, max_length=4096)

    @field_serializer("api_key")
    def persist_credential(self, credential: SecretStr) -> str:
        return credential.get_secret_value()

    def model_spec(self) -> ModelSpec:
        """Adapt this profile through Pydantic AI's OpenAI providers."""
        preset = PRESETS[self.provider]
        responses = preset.api is Provider.OPENAI
        return ModelSpec(
            id=self.runtime_id, provider=preset.api, model_name=self.model,
            vendor=self.provider, base_url=self.endpoint,
            tool_choice_required=preset.tool_choice_required,
            api_surface="responses" if responses else "chat_completions",
            native_structured_output=responses,
        )


def _validate_selection(ids: list[UUID], default_profile_id: UUID | None) -> None:
    unique = set(ids)
    if len(unique) != len(ids) or default_profile_id not in (unique or {None}):
        raise ValueError("Choose one default profile from the distinct configured profiles")


class ModelSettingsUpdate(SettingsModel):
    """Replace the saved profile set, preserving keys for unchanged provider endpoints."""

    expected_revision: UUID
    profiles: tuple[ModelProfileInput, ...]
    default_profile_id: UUID | None

    @model_validator(mode="after")
    def validate_selection(self) -> ModelSettingsUpdate:
        _validate_selection([profile.id for profile in self.profiles], self.default_profile_id)
        return self


class ModelCatalog(SettingsModel):
    revision: UUID = UUID(int=0)
    profiles: tuple[StoredModelProfile, ...] = ()
    default_profile_id: UUID | None = None

    @model_validator(mode="after")
    def validate_selection(self) -> ModelCatalog:
        _validate_selection([profile.id for profile in self.profiles], self.default_profile_id)
        return self

    def install(self) -> None:
        """Make precisely this catalog available to the process and its worker."""
        credentials = {row.runtime_id: (row.model_spec(), row.api_key.get_secret_value()) for row in self.profiles}
        default = next((row.runtime_id for row in self.profiles if row.id == self.default_profile_id), None)
        install_local_model_catalog(credentials, default)


class LocalModelSettings(SettingsModel):
    version: Literal[1] = 1
    active: ModelCatalog = Field(default_factory=ModelCatalog)
    pending: ModelCatalog | None = None

    @property
    def editable(self) -> ModelCatalog:
        """Return the settings that the user last saved."""
        return self.pending if self.pending is not None else self.active


class ModelSettingsConflict(Exception):
    """The settings changed since the browser fetched them."""


class MissingModelCredential(Exception):
    """A new provider endpoint requires an explicit API key."""


class LocalModelSettingsStore:
    """Atomically read and replace private model settings outside the project."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def for_launcher(cls) -> LocalModelSettingsStore:
        """Choose the user's private machine settings or an explicit isolated path."""
        override = os.environ.get("SUSTAINABILITY_DESK_MODEL_SETTINGS_PATH")
        return cls(Path(override) if override else Path.home() / ".config/sustainability-desk/model.json")

    @staticmethod
    def _check_private_file(fd: int) -> None:
        attrs = os.fstat(fd)
        if not stat.S_ISREG(attrs.st_mode) or attrs.st_uid != os.getuid() or attrs.st_mode & 0o077:
            raise OSError("The model settings file must be private to the current user")

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        attrs = self.path.parent.lstat()
        if not stat.S_ISDIR(attrs.st_mode) or attrs.st_uid != os.getuid() or attrs.st_mode & 0o077:
            raise OSError("The model settings directory must be private to the current user")
        fd = os.open(self.path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            self._check_private_file(fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def read(self) -> LocalModelSettings:
        """Read a complete settings snapshot, with no secret material in errors."""
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return LocalModelSettings()
        with os.fdopen(fd, "rb") as stream:
            self._check_private_file(stream.fileno())
            try:
                return LocalModelSettings.model_validate_json(stream.read())
            except ValueError:
                raise OSError("The local model settings file is invalid") from None

    def _write(self, settings: LocalModelSettings) -> None:
        fd, name = tempfile.mkstemp(prefix=".model-settings-", dir=self.path.parent)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(settings.model_dump_json(indent=2))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def stage(self, edit: ModelSettingsUpdate) -> LocalModelSettings:
        """Save a private candidate to apply on a subsequent clean startup."""
        with self._locked():
            settings = self.read()
            if edit.expected_revision != settings.editable.revision:
                raise ModelSettingsConflict()
            existing = {row.id: row for row in settings.editable.profiles}
            profiles = []
            for row in edit.profiles:
                credential = row.api_key
                previous = existing.get(row.id)
                if credential is None and previous and row.endpoint == previous.endpoint and row.provider == previous.provider:
                    credential = previous.api_key
                if credential is None:
                    raise MissingModelCredential()
                profiles.append(StoredModelProfile(**row.model_dump(exclude={"api_key"}), api_key=credential))
            candidate = ModelCatalog(revision=uuid4(), profiles=tuple(profiles), default_profile_id=edit.default_profile_id)
            saved = LocalModelSettings(active=settings.active, pending=candidate)
            self._write(saved)
            return saved

    async def activate_for_launch(self, database: SQLiteDatabase) -> ModelCatalog:
        """Keep pending selections staged while this database has unfinished model work."""
        settings = self.read()
        if settings.pending is None or await database.read(_has_model_work):
            return settings.active
        with self._locked():
            settings = self.read()
            active = settings.pending or settings.active
            self._write(LocalModelSettings(active=active))
            return active


def _has_model_work(connection: sqlite3.Connection) -> bool:
    return bool(connection.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM worker_runs WHERE status IN ('queued', 'running')
            UNION ALL
            SELECT 1 FROM section_regeneration_batches
            WHERE status = 'started' AND lease_expires_at > utc_now()
        )
        """
    ).fetchone()[0])
