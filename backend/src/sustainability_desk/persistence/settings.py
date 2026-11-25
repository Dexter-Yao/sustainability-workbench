# ABOUTME(en): Resolves the standalone workbench's private data root.
# ABOUTME(en): The SQLite database, originals and deliveries all live under this directory.
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND = Path(__file__).resolve().parents[3]


class PersistenceSettings(BaseSettings):
    """Local persistence configuration loaded from the environment and backend/.env."""

    model_config = SettingsConfigDict(
        env_prefix="SUSTAINABILITY_DESK_", env_file=BACKEND / ".env", extra="ignore",
    )

    data_dir: Path = Path.home() / ".local" / "share" / "sustainability-desk"

    @field_validator("data_dir")
    @classmethod
    def absolute_data_dir(cls, value: Path) -> Path:
        """Resolve an explicit directory without depending on the launcher's working directory."""
        value = value.expanduser()
        if not value.is_absolute():
            raise ValueError("The workbench data directory must be an absolute path")
        return value

    @property
    def database_path(self) -> Path:
        """Path to the single SQLite database."""
        return self.data_dir / "workbench.sqlite3"

    @property
    def local_storage_root(self) -> Path:
        """Root for original attachments and on-demand export archives."""
        return self.data_dir / "objects"

    @property
    def artifact_root(self) -> Path:
        """Root for verified generation deliveries."""
        return self.data_dir / "deliveries"


@lru_cache(maxsize=1)
def persistence_settings() -> PersistenceSettings:
    """Load the process-local workbench configuration."""
    return PersistenceSettings()
