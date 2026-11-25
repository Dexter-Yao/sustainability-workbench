# ABOUTME(en): Seed the local plugin with existing synthetic Jinli inputs and selected originals.
# ABOUTME(en): Only the board statement is generated in this acceptance slice.
from __future__ import annotations

from pathlib import Path
from shutil import copyfile
from uuid import uuid4

from local_e2e_fixture import (
    load_local_e2e_fixture_recipe,
    synthesize_stored_report_state,
)
from sustainability_desk.plugin_integration.report_session import (
    ReportSession,
    ReportSessionView,
)
from sustainability_desk.plugin_workspace.review import (
    BoardEvidenceSelection,
    EvidenceLocation,
)

JINLI = Path(__file__).parent / "fixtures" / "local_e2e" / "jinli"
OVERSIGHT = "board.oversight"
STRATEGY = "board.management_approach"
PROGRESS = "board.progress_review"
OVERSIGHT_DOC = "環境社會及管治工作小組職權範圍.docx"
STRATEGY_DOC = "2025年度董事會及環境社會管治運作說明.docx"
FOREIGN_DOC = "2025年度業務回顧及經營情況說明.docx"


def seed_jinli_plugin_workspace(root: Path) -> ReportSessionView:
    """Prepare one board task using two file-backed carriers and one structured answer."""
    recipe = load_local_e2e_fixture_recipe(JINLI / "jinli_report_inputs.zh-Hant.yaml")
    file_backed = {
        "board_statement.q_oversight",
        "board_statement.q_management_approach",
    }
    recipe = recipe.model_copy(
        update={
            "inputWrites": [
                write
                for write in recipe.inputWrites
                if write.target_key not in file_backed
            ],
        }
    )
    report_id = uuid4()
    state = synthesize_stored_report_state(recipe, report_id=report_id)
    names = (OVERSIGHT_DOC, STRATEGY_DOC, FOREIGN_DOC)
    for name in names:
        copyfile(JINLI / "materials_docx" / name, root / name)

    session = ReportSession(root)
    initial = session.initialize(
        state,
        package=recipe.knowledge_package,
        selected_paths=names,
        report_id=report_id,
    )
    return session.save_evidence(
        initial.workspace.revision,
        BoardEvidenceSelection(
            citations_by_block={
                OVERSIGHT: (
                    EvidenceLocation(relative_path=OVERSIGHT_DOC, ordinals=(6, 25, 26)),
                ),
                STRATEGY: (
                    EvidenceLocation(
                        relative_path=STRATEGY_DOC, ordinals=(9, 17, 18, 19)
                    ),
                ),
            }
        ),
    )
