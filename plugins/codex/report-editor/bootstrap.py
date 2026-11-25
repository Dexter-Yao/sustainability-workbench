# ABOUTME(en): Starts the bundled report runtime with no source checkout or provider credentials.
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import sys


def main() -> None:
    """Run the selected project's MCP server or its explicit workspace setup command."""
    plugin = Path(__file__).resolve().parent
    runtime = plugin / "runtime"
    platform_file = runtime / "platform.json"
    if not platform_file.is_file():
        raise SystemExit("Build the local marketplace before installing the report plugin.")
    target = json.loads(platform_file.read_text(encoding="utf-8"))
    if sys.version_info[:2] != (3, 12) or target != {
        "system": platform.system(), "machine": platform.machine(),
    }:
        raise SystemExit("Use CPython 3.12 and a report plugin package for this platform.")
    sys.path[:0] = [str(runtime / "src"), str(runtime / "site-packages")]

    if len(sys.argv) > 1:
        from sustainability_desk.plugin_integration.__main__ import main as workspace_cli

        workspace_cli(sys.argv[1:])
    else:
        from sustainability_desk.plugin_integration.mcp_server import main as serve

        project = os.environ.get("SUSTAINABILITY_WORKBENCH_PROJECT")
        if not project:
            raise SystemExit("Set SUSTAINABILITY_WORKBENCH_PROJECT to an explicitly selected project.")
        serve(["--assets", str(plugin), "--project", project])


if __name__ == "__main__":
    main()
