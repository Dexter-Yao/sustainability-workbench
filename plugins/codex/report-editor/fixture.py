# ABOUTME(en): Builds a disposable editor projection from the shared Jinli Traditional Chinese corpus.
# ABOUTME(en): Seeds hand-written prose in existing report blocks and stages illustrative review outcomes.
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Iterator

from docx import Document

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend" / "tests"))

from local_e2e_fixture import (  # noqa: E402
    load_local_e2e_fixture_recipe,
    load_local_e2e_selection_manifest,
    synthesize_stored_report_state,
    verify_selected_materials,
)
from sustainability_desk.contract.models import Inline, Section  # noqa: E402
from sustainability_desk.contract.report_revision import build_report_revision  # noqa: E402
from sustainability_desk.contract.stored_report_state import StoredReportStateV4  # noqa: E402
from sustainability_desk.export.docx_renderer import build_document_render_plan  # noqa: E402

CORPUS = ROOT / "backend/tests/fixtures/local_e2e/jinli"
CHAPTERS = ("about_report.scope", "sm.stakeholder", "supply_chain_management")
TEXT = {
    "supply_chain.gov_policy": (
        "晉澧精密於報告期內共有 213 家活躍供應商。所有活躍供應商均已簽署"
        "《供應商行為準則》，並完成環境、社會及管治自評問卷。"
    ),
    "supply_chain.strategy_green_procurement": (
        "本公司向 68 家主要材料及外協供應商發出溫室氣體數據問卷，"
        "其中 31 家回覆並提供排放或能源數據。採購部與環境、健康及安全部據此建立範圍三採購類別的核算口徑。"
    ),
    "supply_chain.iro_engagement_and_risk": (
        "年內共進行 42 次供應商現場審核，發現 58 項不符合事項。截至年末，"
        "51 項已關閉，餘下 7 項仍在跟進中。"
    ),
}


def walk(sections: list[Section]) -> Iterator[Section]:
    """Yield sections in document order."""
    for section in sections:
        yield section
        yield from walk(section.children or [])


def main(output: Path) -> None:
    """Round-trip the shared state and material manifest before writing the review fixture."""
    recipe = load_local_e2e_fixture_recipe(CORPUS / "jinli_report_inputs.zh-Hant.yaml")
    manifest = load_local_e2e_selection_manifest(CORPUS / "jinli_materials.yaml")
    package = recipe.knowledge_package
    materials = verify_selected_materials(manifest, package=package)
    supplier_record = next(item for item in materials if item.selection.caseId == "material-02")
    source_doc = Document(supplier_record.absolute_path)
    source_name = supplier_record.absolute_path.name
    state = synthesize_stored_report_state(recipe)
    output.parent.mkdir(parents=True, exist_ok=True)
    state_file = output.with_name("jinli-inputs.json")
    state_file.write_text(state.model_dump_json(), encoding="utf-8")
    restored = StoredReportStateV4.model_validate_json(state_file.read_bytes())
    report = build_report_revision(restored, package=package)

    for section in walk(report.sections):
        for block in section.blocks:
            if block.id in TEXT:
                block.content = [Inline(kind="text", text=TEXT[block.id])]
                block.state = "ready"
    plan = build_document_render_plan(report)
    sections = {section.key: section for section in walk(plan.report.sections)}
    rendered_text = {unit.block_id: unit.text for unit in plan.units if unit.kind == "paragraph"}
    rendered_tables = {unit.block_id for unit in plan.units if unit.kind == "table"}
    table = source_doc.tables[2]
    source_by_block = {
        "supply_chain.gov_policy": {
            "name": source_name,
            "location": "表三 · 供應商管理慣例",
            "excerpts": ["、".join(cell.text for cell in row.cells) for row in table.rows[1:3]],
        },
        **{
            block_id: {
                "name": source_name,
                "location": f"第 {index} 段 · {source_doc.paragraphs[index - 2].text}",
                "excerpts": [source_doc.paragraphs[index - 1].text],
            }
            for block_id, index in (
                ("supply_chain.strategy_green_procurement", 14),
                ("supply_chain.iro_engagement_and_risk", 12),
            )
        },
    }
    chapters = []
    for key in CHAPTERS:
        chapter = sections[key]
        groups = []
        for section in walk([chapter]):
            blocks = []
            for block in section.blocks:
                if block.id in rendered_text:
                    blocks.append({
                        "kind": "paragraph",
                        "id": block.id,
                        "text": rendered_text[block.id],
                        "editable": block.id in TEXT,
                        "evidence": source_by_block.get(block.id),
                    })
                if block.id in rendered_tables and block.table:
                    blocks.append({
                        "kind": "table",
                        "id": block.id,
                        "caption": block.table.caption,
                        "rows": [
                            ["、".join(cell.value) if isinstance(cell.value, list) else cell.value or ""
                             for cell in row.children]
                            for row in block.table.children
                        ],
                    })
            if blocks:
                groups.append({"id": section.key, "title": section.title if section is not chapter else "", "blocks": blocks})
        chapters.append({"id": key, "title": chapter.title, "groups": groups})

    projection = {
        "title": "環境、社會及管治報告",
        "company": recipe.reportingEntity,
        "year": recipe.reportingYear,
        "initialChapter": "supply_chain_management",
        "chapters": chapters,
        "review": [
            {"id": "supplier_practices", "status": "confirmable", "title": "供應商準則及自評",
             "blockId": "supply_chain.gov_policy"},
            {"id": "supplier_audits", "status": "confirmable", "title": "現場審核與整改",
             "blockId": "supply_chain.iro_engagement_and_risk"},
            {"id": "scope_three", "status": "blocked", "title": "範圍三採購類別排放量",
             "blockId": "supply_chain.strategy_green_procurement",
             "reason": "資料已說明核算口徑，尚無可披露數值。"},
        ],
    }
    output.write_text(json.dumps(projection, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
