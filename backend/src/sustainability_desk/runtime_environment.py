# ABOUTME(en): Runtime labels for local release and observation records.
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from sustainability_desk.persistence.settings import persistence_settings

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND = Path(__file__).resolve().parents[2]


class RuntimeEnvironment(BaseSettings):
    """进程级运行标识；不承载密钥。"""

    model_config = SettingsConfigDict(
        env_prefix="SUSTAINABILITY_DESK_",
        env_file=BACKEND / ".env",
        extra="ignore",
    )

    environment: Literal["local", "development", "production", "test"] = "local"
    release_id: str = "local"
    git_sha: str = "unknown"
    observability_root: Path | None = None


@lru_cache(maxsize=1)
def runtime_environment() -> RuntimeEnvironment:
    """读取并缓存当前进程运行环境。"""
    runtime = RuntimeEnvironment()
    if runtime.observability_root is None:
        runtime.observability_root = persistence_settings().data_dir / "observability"
    return runtime
