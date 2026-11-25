# ABOUTME(en): Exercises the stdio server entry point and panel-only report receipts.
from __future__ import annotations

import json
import os
from pathlib import Path
from subprocess import PIPE, Popen
import sys
from typing import Any

from sustainability_desk.contract.knowledge_packages import load_knowledge_package
from sustainability_desk.contract.stored_report_state import empty_stored_report_state
from sustainability_desk.plugin_integration.chapter_tasks import block_ref
from sustainability_desk.plugin_integration.references import reference
from sustainability_desk.plugin_integration.report_session import ReportSession

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins/codex/report-editor"
CHAPTER = "board_statement"
BLOCK = "board.oversight"


def test_mcp_panel_private_state_and_guarded_actions(tmp_path: Path) -> None:
    """Mount the panel, save real text, reopen it and enforce the formal export gate."""
    project = tmp_path
    source = "selected.txt"
    (project / source).write_text("合成材料第一行\n董事會於報告期內監督可持續發展事宜。\n", encoding="utf-8")
    session = ReportSession(project)
    session.initialize(
        empty_stored_report_state(),
        package=load_knowledge_package("hkex_zh_hant"),
        selected_paths=(source,),
    )
    env = dict(
        os.environ,
        PYTHONPATH=str(ROOT / "backend/src"),
    )
    with Popen(
        [sys.executable, "-m", "sustainability_desk.plugin_integration.mcp_server",
         "--assets", str(PLUGIN), "--project", str(project)],
        cwd=project, env=env,
        stdin=PIPE, stdout=PIPE, stderr=PIPE, text=True, encoding="utf-8",
    ) as process:
        serial = 0

        def rpc(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            nonlocal serial
            serial += 1
            assert process.stdin is not None and process.stdout is not None
            print(json.dumps({"jsonrpc": "2.0", "id": serial, "method": method, "params": params or {}}),
                  file=process.stdin, flush=True)
            reply = process.stdout.readline()
            assert reply, "" if process.stderr is None else process.stderr.read()
            response = json.loads(reply)
            assert response["id"] == serial and "error" not in response
            return response["result"]

        def call(name: str, **args: Any) -> dict[str, Any]:
            return rpc("tools/call", {"name": name, "arguments": args})

        def block_text(panel: dict[str, Any]) -> str:
            return next(
                block["text"]
                for chapter in panel["chapters"] if chapter["id"] == CHAPTER
                for group in chapter["groups"]
                for block in group["blocks"] if block["id"] == BLOCK
            )

        try:
            assert rpc("initialize", {"protocolVersion": "2025-11-25"})["protocolVersion"] == "2025-11-25"
            tools = {tool["name"]: tool for tool in rpc("tools/list")["tools"]}
            for name in ("read_report", "save_chapter", "confirm_evidence", "export_word"):
                assert tools[name]["_meta"]["ui"]["visibility"] == ["app"]
            uri = tools["open_report"]["_meta"]["ui"]["resourceUri"]
            resource = rpc("resources/read", {"uri": uri})["contents"][0]
            assert resource["mimeType"] == "text/html;profile=mcp-app"
            assert '<script type="module">' in resource["text"] and "./editor.css" not in resource["text"]

            opened = call("open_report")
            assert opened["structuredContent"] == {"opened": True}
            panel = opened["_meta"]["report"]
            assert panel["initialChapter"] == CHAPTER and panel["language"] == "zh-Hant"
            personal = {"reportId": panel["reportId"], "panelToken": opened["_meta"]["panelToken"]}
            revision = panel["revision"]
            assert call("read_report", **(personal | {"panelToken": "invalid"}))["structuredContent"]["code"] == "PANEL_REQUIRED"

            status = call("get_report_status")["structuredContent"]
            assert status["stage"] == "collecting" and status["revision"] == revision
            tasks = call("list_chapter_tasks", revision=revision, chapterRef=reference("chapter", CHAPTER))
            assert block_ref(BLOCK) in [item["ref"] for item in tasks["structuredContent"]["tasks"]]
            excerpt = call("read_selected_source", revision=revision, sourceRef=reference("source", source),
                           firstOrdinal=2, limit=1)
            assert excerpt["structuredContent"]["excerpts"][0]["text"] == "董事會於報告期內監督可持續發展事宜。"

            correction = "董事會定期檢視可持續發展事宜及進度。"
            edits = [{"blockId": BLOCK, "text": correction}]
            saved = call("save_chapter", **personal, revision=revision, chapterId=CHAPTER, edits=edits)
            assert "structuredContent" not in saved
            current = saved["_meta"]["report"]["revision"]
            assert current != revision
            assert block_text(call("read_report", **personal)["_meta"]["report"]) == correction
            stale = call("save_chapter", **personal, revision=revision, chapterId=CHAPTER, edits=edits)
            assert stale["structuredContent"]["code"] == "STALE_REVISION"
            assert stale["_meta"]["current"]["revision"] == current
            blocked = call("export_word", **personal, revision=current)
            assert blocked["structuredContent"]["code"] == "EXPORT_BLOCKED"
        finally:
            assert process.stdin is not None
            process.stdin.close()
            assert process.wait(timeout=15) == 0
