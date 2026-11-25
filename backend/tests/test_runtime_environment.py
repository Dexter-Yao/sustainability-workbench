# ABOUTME(en): Checks local workbench paths and observation root configuration.
import pytest

from sustainability_desk.persistence.settings import PersistenceSettings, persistence_settings
from sustainability_desk.runtime_environment import runtime_environment


def test_runtime_uses_local_data_directory_for_state_and_traces():
    settings = persistence_settings()
    assert settings.database_path == settings.data_dir / "workbench.sqlite3"
    assert settings.artifact_root == settings.data_dir / "deliveries"
    assert runtime_environment().observability_root == settings.data_dir / "observability"


def test_relative_data_dir_is_rejected():
    with pytest.raises(ValueError, match="absolute path"):
        PersistenceSettings(data_dir="relative")
