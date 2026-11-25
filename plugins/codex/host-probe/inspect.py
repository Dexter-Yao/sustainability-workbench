# ABOUTME(en): Reports protocol and bundle evidence from the installed macOS ChatGPT desktop app.
# ABOUTME(en): Reads the bundle and generates the app-server schema in the caller's output directory.
from __future__ import annotations

import argparse
import json
from pathlib import Path
import plistlib
import struct
import subprocess
from typing import Iterator

SIGNALS = (
    "ui/initialize",
    "ui/request-display-mode",
    "ui/update-model-context",
    "MCP model context requires an available composer",
    "mcpServer/resource/read",
    "mcpServer/tool/call",
    "preferredModelDisplayMode",
    "mcpAppUi",
)


def javascript_assets(tree: dict, prefix: str = "") -> Iterator[tuple[str, dict]]:
    """Yield packed JavaScript assets without unpacking or running the desktop bundle."""
    for name, entry in tree.items():
        if "files" in entry:
            yield from javascript_assets(entry["files"], prefix + name + "/")
        elif name.endswith(".js") and "offset" in entry:
            yield prefix + name, entry


def bundle_signals(bundle: Path) -> dict[str, list[str]]:
    """Find protocol and composer-gate markers in packed desktop JavaScript."""
    matches: dict[str, list[str]] = {signal: [] for signal in SIGNALS}
    with bundle.open("rb") as stream:
        _, header_size = struct.unpack("<II", stream.read(8))
        header = stream.read(header_size)
        json_size = struct.unpack_from("<I", header, 4)[0]
        tree = json.loads(header[8 : 8 + json_size])["files"]
        for path, entry in javascript_assets(tree):
            stream.seek(8 + header_size + int(entry["offset"]))
            content = stream.read(entry["size"])
            for signal in SIGNALS:
                if signal.encode() in content:
                    matches[signal].append(path)
    return matches


def inspect(app: Path, output: Path) -> None:
    """Record the desktop build, bundled CLI protocol and exact matching asset paths."""
    resources = app / "Contents/Resources"
    cli = resources / "codex-cli/CodexCLI.app/Contents/MacOS/codex"
    with (app / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    cli_version = subprocess.run([cli, "--version"], check=True, capture_output=True, text=True).stdout.strip()
    schema = output / "app-server"
    schema.mkdir(parents=True, exist_ok=True)
    subprocess.run([cli, "app-server", "generate-json-schema", "--out", schema], check=True)
    requests = json.loads((schema / "ClientRequest.json").read_text(encoding="utf-8"))
    methods = sorted(
        method
        for variant in requests["oneOf"]
        for method in variant.get("properties", {}).get("method", {}).get("enum", [])
        if method in {"mcpServer/resource/read", "mcpServer/tool/call", "mcpServerStatus/list"}
    )
    item = json.loads((schema / "v2/ItemCompletedNotification.json").read_text(encoding="utf-8"))
    ui = item["definitions"].get("McpAppUi", {}).get("properties", {})
    report = {
        "desktopVersion": info["CFBundleShortVersionString"],
        "desktopBuild": info["CFBundleVersion"],
        "bundledCli": cli_version,
        "protocolMethods": methods,
        "uiMetadata": ui,
        "bundleMarkers": bundle_signals(resources / "app.asar"),
    }
    (output / "desktop-capabilities.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--app", type=Path, default=Path("/Applications/ChatGPT.app"))
    args = parser.parse_args()
    inspect(args.app, args.output)
