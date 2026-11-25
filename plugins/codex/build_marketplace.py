# ABOUTME(en): Builds an installable Codex marketplace with the locked local report runtime.
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "plugins/codex"
ASSETS = (
    ".codex-plugin/plugin.json", ".mcp.json", "README.md", "bootstrap.py",
    "editor.css", "editor.mjs", "index.html", "messages.mjs", "run-mcp.sh",
    "store.mjs", "transport.mjs",
)


def build_marketplace(destination: Path, *, offline: bool = False) -> None:
    """Build a platform-specific marketplace without copying virtual environments."""
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Build the runtime with CPython 3.12.")
    destination = destination.resolve()
    if destination.is_relative_to(ROOT):
        raise SystemExit("Choose a build directory outside the source checkout.")
    if destination.exists():
        raise SystemExit("Choose a new output directory.")
    offline_option = ["--offline"] if offline else []
    destination.mkdir(parents=True)
    try:
        shutil.copytree(CATALOG / ".claude-plugin", destination / ".claude-plugin")
        source = CATALOG / "report-editor"
        plugin = destination / "report-editor"
        for asset in ASSETS:
            target = plugin / asset
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / asset, target)
        shutil.copytree(source / "skills", plugin / "skills")
        shutil.copy2(ROOT / "LICENSE", plugin / "LICENSE")

        runtime = plugin / "runtime"
        backend = ROOT / "backend"
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
        shutil.copytree(backend / "src", runtime / "src", ignore=ignore)
        shutil.copytree(backend / "data", runtime / "data", ignore=ignore)
        requirements = runtime / "requirements.txt"
        subprocess.run(
            ["uv", "export", "--project", str(backend), "--locked", "--only-group",
             "codex-plugin", "--no-header", "--output-file", str(requirements),
             "--quiet", *offline_option],
            check=True,
        )
        subprocess.run(
            ["uv", "pip", "sync", "--python", sys.executable, "--target",
             str(runtime / "site-packages"), "--require-hashes",
             "--only-binary", ":all:", str(requirements), *offline_option],
            check=True,
        )
        (runtime / "platform.json").write_text(
            json.dumps({"system": platform.system(), "machine": platform.machine()}) + "\n",
            encoding="utf-8",
        )
    except BaseException:
        shutil.rmtree(destination)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--offline", action="store_true")
    options = parser.parse_args()
    build_marketplace(options.destination, offline=options.offline)
