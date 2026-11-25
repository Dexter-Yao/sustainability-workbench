# ABOUTME(en): Derives the Codex panel view from the saved report and formal review decisions.
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from sustainability_desk.contract.knowledge_packages import knowledge_package_of
from sustainability_desk.contract.language import list_separator
from sustainability_desk.contract.models import ExplicitGenerationEvidenceSelector, Section
from sustainability_desk.contract.renderability import renderable_table_rows
from sustainability_desk.contract.report_values import display_report_ref
from sustainability_desk.contract.visibility import visible
from sustainability_desk.export.docx_renderer import build_document_render_plan
from sustainability_desk.plugin_integration.chapter_tasks import report_chapters
from sustainability_desk.plugin_tasks.board_statement import EvidenceFinding
from sustainability_desk.plugin_workspace._section_edits import is_editable_paragraph

if TYPE_CHECKING:
    from sustainability_desk.plugin_integration.report_session import ReportSessionView

EDITOR_URI = "ui://sustainability-workbench/report-editor.html"
EDITOR_MIME = "text/html;profile=mcp-app"
EDITOR_RESOURCE = {"uri": EDITOR_URI, "name": "Sustainability Workbench", "mimeType": EDITOR_MIME}


def editor_resource(assets: Path) -> dict[str, object]:
    """Load a self-contained panel for a sandboxed host that serves one HTML resource."""
    html = (assets / "index.html").read_text(encoding="utf-8")
    css = (assets / "editor.css").read_text(encoding="utf-8")
    modules = []
    for filename in ("messages.mjs", "transport.mjs", "editor.mjs"):
        source = (assets / filename).read_text(encoding="utf-8")
        source = re.sub(r'^import [^\n]+ from "\./(?:messages|transport)\.mjs";\n', "", source, flags=re.M)
        modules.append(re.sub(r"^export (?=(?:async )?function |const )", "", source, flags=re.M))
    script = "\n\n".join(modules)
    if re.search(r"</script", script, flags=re.IGNORECASE) or re.search(r"</style", css, flags=re.IGNORECASE):
        raise ValueError("Invalid local editor assets")
    stylesheet = '<link rel="stylesheet" href="./editor.css">'
    module_tag = '<script type="module" src="./editor.mjs"></script>'
    if html.count(stylesheet) != 1 or html.count(module_tag) != 1:
        raise ValueError("Editor asset entry points changed")
    html = html.replace(stylesheet, f"<style>\n{css}\n</style>").replace(
        module_tag, f'<script type="module">\n{script}\n</script>'
    )
    return {**EDITOR_RESOURCE, "text": html, "_meta": {
        "ui": {"csp": {"connectDomains": [], "resourceDomains": []}},
        "openai/ui": {"preferredModelDisplayMode": "fullscreen"},
    }}


def _evidence(finding: EvidenceFinding, view: ReportSessionView) -> dict[str, object] | None:
    if not finding.citations:
        return None
    sources = []
    for citation in finding.citations:
        locator = citation.locator
        source_id = citation.revision.source_id
        _, kind, ordinal = locator.split(":")
        sources.append({
            "name": view.evidence_sources[source_id],
            "kind": kind,
            "ordinal": int(ordinal),
            "excerpts": [view.excerpts[source_id][locator]],
        })
    return {**sources[0], "sources": sources}


def panel_report(view: ReportSessionView) -> dict[str, object]:
    """Project directly editable paragraphs and display-only sections from one saved snapshot."""
    workspace = view.workspace
    report = workspace.report
    plan = build_document_render_plan(report)
    language = knowledge_package_of(report).language
    separator = list_separator(language)
    paragraphs: dict[str, list[str]] = defaultdict(list)
    tables = set()
    for unit in plan.units:
        if unit.kind in {"paragraph", "list"}:
            paragraphs[unit.block_id].append(unit.text)
        elif unit.kind == "table":
            tables.add(unit.block_id)
    findings = {finding.block_id: finding for finding in view.findings}
    question_prompts = {
        intake.key: intake.prompt for intake in report.intakeItems if visible(intake, report)
    }
    labels: dict[str, str] = {}

    def groups(section: Section, *, top: bool = False) -> list[dict]:
        if not visible(section, report):
            return []
        blocks = []
        for block in section.blocks:
            if not visible(block, report):
                continue
            if block.id in tables and block.table:
                blocks.append({
                    "kind": "table", "id": block.id, "caption": block.table.caption,
                    "rows": [
                        [separator.join(cell.value) if isinstance(cell.value, list) else cell.value or ""
                         for cell in row.children]
                        for row in renderable_table_rows(block.table, plan.report, block.id)
                    ],
                })
            elif block.type == "paragraph" and block.state != "omitted":
                editable = is_editable_paragraph(block)
                if block.id not in paragraphs and not editable:
                    continue
                labels[block.id] = section.title
                selector = block.generation.inputs.evidence if block.generation else None
                if block.id in findings and isinstance(selector, ExplicitGenerationEvidenceSelector):
                    questions = [question_prompts[key] for key in selector.intakeItems if key in question_prompts]
                    if questions:
                        labels[block.id] = " ".join(questions)
                blocks.append({
                    "kind": "paragraph", "id": block.id, "text": "\n".join(paragraphs.get(block.id, ())),
                    "editable": editable, "edited": block.id in workspace.edited_block_ids,
                    "evidence": _evidence(findings[block.id], view) if block.id in findings else None,
                })
        local = [{"id": section.key, "title": "" if top else section.title, "blocks": blocks}] if blocks else []
        return local + [group for child in section.children or [] for group in groups(child)]

    writable_chapters = {chapter.key: chapter.ref for chapter in report_chapters(report) if chapter.blocks}
    chapters = []
    for section in plan.report.sections:
        chapter_groups = groups(section, top=True)
        if chapter_groups:
            chapters.append({
                "id": section.key, "title": section.title, "groups": chapter_groups,
                "ref": writable_chapters.get(section.key),
                "generationAvailable": section.key in writable_chapters,
            })
    review = [{
        "id": finding.block_id,
        "title": labels.get(finding.block_id),
        "blockId": finding.block_id,
        "status": "confirmable" if finding.status in {"pending_confirmation", "confirmed"} else "blocked",
        "confirmed": finding.status == "confirmed",
        "fingerprint": finding.basis_fingerprint if finding.status == "pending_confirmation" else None,
        "canResolveConflict": finding.status == "conflict"
        and finding.block_id in workspace.board_review.selection.conflicting_blocks,
        "diagnosticCode": finding.status,
        "evidence": _evidence(finding, view),
    } for finding in view.findings if finding.status != "user_statement"]
    review.extend({
        "id": f"diagnostic-{index}", "title": labels.get(issue.blockId or ""),
        "blockId": issue.blockId if issue.blockId in labels else None,
        "status": "blocked", "confirmed": False, "diagnosticCode": issue.code,
        "diagnosticParams": issue.params,
    } for index, issue in enumerate(view.diagnostics.issues) if issue.level == "block")
    initial = next((chapter["id"] for chapter in chapters if chapter["id"] == "board_statement"), None)
    return {
        "reportId": str(view.report_id),
        "revision": str(workspace.revision),
        "title": report.title,
        "company": display_report_ref("company_registered_name", report),
        "year": display_report_ref("reporting_year", report),
        "language": language,
        "initialChapter": initial or (chapters[0]["id"] if chapters else None),
        "lastChapter": workspace.last_section_key,
        "selectedFiles": [source.relative_path for source in workspace.sources],
        "chapters": chapters,
        "review": review,
        "exportReady": view.export_ready,
    }
