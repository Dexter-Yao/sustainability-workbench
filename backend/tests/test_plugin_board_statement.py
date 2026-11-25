# ABOUTME(en): Offline replay using Jinli's stored report and located excerpts from its verified DOCX corpus.
# ABOUTME(en): Semantic mappings, conflict findings and paragraph responses stand in for the host.
from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from docx import Document
import pytest

from local_e2e_fixture import (
    load_local_e2e_fixture_recipe,
    load_local_e2e_selection_manifest,
    synthesize_stored_report_state,
    verify_selected_materials,
)
from sustainability_desk.contract.models import Report
from sustainability_desk.contract.report_revision import build_report_revision
from sustainability_desk.contract.stored_report_state import StoredReportStateV4
from sustainability_desk.llm.generation_guardrails import GuardrailViolation
from sustainability_desk.material.intake.file_agent_contract import (
    FileDossier,
    FileMaterial,
    FileSourceRevision,
    file_dossier_fingerprint,
)
from sustainability_desk.material.mapping.decisions import BlockMaterialDecisionDraft, MappingDecisionError
from sustainability_desk.plugin_tasks.board_statement import (
    BoardStatementTask,
    EvidenceFinding,
    prepare_board_statement,
)

_JINLI = Path(__file__).resolve().parent / "fixtures" / "local_e2e" / "jinli"
_REPORT_ID = uuid5(NAMESPACE_URL, "jinli-board-statement-replay")
_OVERSIGHT = "board.oversight"
_STRATEGY = "board.management_approach"
_PROGRESS = "board.progress_review"
_SUFFICIENT_USER_BLOCKS = frozenset({_PROGRESS})
_BOARD_SCOPE = "report-area:board_statement"
_OVERSIGHT_DOC = "環境社會及管治工作小組職權範圍.docx"
_STRATEGY_DOC = "2025年度董事會及環境社會管治運作說明.docx"
_FOREIGN_DOC = "2025年度業務回顧及經營情況說明.docx"


@dataclass(frozen=True)
class _ReplayInputs:
    report: Report
    paths: dict[str, Path]
    dossiers: tuple[FileDossier, ...]
    mapping: tuple[BlockMaterialDecisionDraft, ...]
    locators: dict[UUID, str]


def _located_dossier(
    path: Path, scope: str, paragraphs: tuple[int, ...], *, source_id: UUID | None = None
) -> tuple[FileDossier, dict[UUID, str]]:
    document = Document(path)
    revision = FileSourceRevision(
        source_id=source_id or uuid5(NAMESPACE_URL, path.name),
        source_sha256=sha256(path.read_bytes()).hexdigest(),
        declaration_revision=1,
    )
    materials = tuple(
        FileMaterial(
            material_id=uuid5(revision.source_id, f"paragraph:{ordinal}"),
            applicable_scope_ids=(scope,), content_markdown=document.paragraphs[ordinal - 1].text,
        )
        for ordinal in paragraphs
    )
    reason = "Synthetic file fixture reviewed against its document paragraphs."
    dossier = FileDossier(
        source_revision=revision, relevance="relevant", relevance_reason=reason, materials=materials,
        dossier_fingerprint=file_dossier_fingerprint(
            source_revision=revision, relevance="relevant", relevance_reason=reason,
            materials=materials, attention_items=(),
        ),
    )
    return dossier, {
        material.material_id: f"docx:paragraph:{ordinal}"
        for material, ordinal in zip(materials, paragraphs, strict=True)
    }


@pytest.fixture(scope="module")
def replay(tmp_path_factory: pytest.TempPathFactory) -> _ReplayInputs:
    """Round-trip the shared fixture through the stored report contract and verify its source files."""
    recipe = load_local_e2e_fixture_recipe(_JINLI / "jinli_report_inputs.zh-Hant.yaml")
    file_backed_answers = {"board_statement.q_oversight", "board_statement.q_management_approach"}
    report_recipe = recipe.model_copy(update={
        "inputWrites": [write for write in recipe.inputWrites if write.target_key not in file_backed_answers],
    })
    state = synthesize_stored_report_state(report_recipe, report_id=_REPORT_ID)
    snapshot = tmp_path_factory.mktemp("jinli-plugin-task") / "report.json"
    snapshot.write_text(state.model_dump_json(), encoding="utf-8")
    restored = StoredReportStateV4.model_validate_json(snapshot.read_bytes())
    report = build_report_revision(restored, package=recipe.knowledge_package)
    manifest = load_local_e2e_selection_manifest(_JINLI / "jinli_materials.yaml")
    paths = {
        item.absolute_path.name: item.absolute_path
        for item in verify_selected_materials(manifest, package=recipe.knowledge_package)
    }

    oversight, oversight_locators = _located_dossier(paths[_OVERSIGHT_DOC], _BOARD_SCOPE, (6, 25, 26))
    strategy, strategy_locators = _located_dossier(paths[_STRATEGY_DOC], _BOARD_SCOPE, (9, 17, 18, 19))
    foreign, foreign_locators = _located_dossier(paths[_FOREIGN_DOC], "report-area:company_intro", (8,))
    mapping = (
        BlockMaterialDecisionDraft(
            block_id=_OVERSIGHT, disposition="supported", material_ids=tuple(oversight_locators),
            reason="Responsibilities and reporting path are described in the terms of reference.",
        ),
        BlockMaterialDecisionDraft(
            block_id=_STRATEGY, disposition="supported", material_ids=tuple(strategy_locators),
            reason="Management principles and the materiality process are described in the board record.",
        ),
        BlockMaterialDecisionDraft(block_id=_PROGRESS, disposition="context_only", reason="User answered."),
    )
    return _ReplayInputs(
        report, paths, (oversight, strategy, foreign), mapping,
        oversight_locators | strategy_locators | foreign_locators,
    )


def _task(replay: _ReplayInputs, *, report_id: UUID = _REPORT_ID) -> BoardStatementTask:
    return prepare_board_statement(
        replay.report, report_id=report_id, dossiers=replay.dossiers,
        mapping=replay.mapping, locators=replay.locators, sufficient_user_blocks=_SUFFICIENT_USER_BLOCKS,
    )


def _pending(findings: tuple[EvidenceFinding, ...]) -> frozenset[str]:
    return frozenset(
        finding.basis_fingerprint for finding in findings
        if finding.status == "pending_confirmation" and finding.basis_fingerprint is not None
    )


def _host_paragraph(text: str) -> str:
    return json.dumps({"variants": [{"content": text}]}, ensure_ascii=False)


def test_scoped_drafts_and_one_confirmation_batch(replay: _ReplayInputs) -> None:
    task = _task(replay)
    findings = task.diagnose()
    assert [(finding.block_id, finding.status) for finding in findings] == [
        (_OVERSIGHT, "pending_confirmation"), (_STRATEGY, "pending_confirmation"), (_PROGRESS, "user_statement"),
    ]
    assert task.export_blockers() == findings[:2]
    assert findings[0].citations[1].locator == "docx:paragraph:25"
    assert findings[0].citations[1].revision.source_sha256 == sha256(replay.paths[_OVERSIGHT_DOC].read_bytes()).hexdigest()
    assert findings[2].citations == ()

    system, user = task.prompt(_OVERSIGHT)
    assert "工作小組每半年向董事會提交書面匯報" in user
    assert "董事會如何監管環境、社會及管治事宜" not in user
    assert "董事會於 2024 年批准三項可量化目標" in task.prompt(_PROGRESS)[1]
    wire_text = system + user
    for excluded in (
        "docx:paragraph", "board.oversight", _OVERSIGHT_DOC, findings[0].citations[0].revision.source_sha256,
        "312 份", "出貨不良率", "三項可量化目標", str(replay.dossiers[0].materials[0].material_id),
    ):
        assert excluded not in wire_text

    for block_id, text in (
        (_OVERSIGHT, "工作小組每半年向董事會提交書面匯報，內容包括目標進度和重大事項。"),
        (_STRATEGY, "董事會確立合規營運、綠色製造及以人為本的管理方針，並審視重要性評估結果。"),
        (_PROGRESS, "董事會每年 9 月檢討目標進度，並可按業務發展調整目標。"),
    ):
        proposal = task.validate_proposal(block_id, _host_paragraph(text))
        assert (proposal.block_id, proposal.content) == (block_id, text)
        task.require_current_proposal(proposal)

    confirmed = task.confirm(_pending(findings))
    assert len(confirmed) == 2
    assert [finding.status for finding in task.diagnose(confirmed)] == ["confirmed", "confirmed", "user_statement"]
    assert task.export_blockers(confirmed) == ()
    other_report = _task(replay, report_id=uuid5(NAMESPACE_URL, "another-jinli-report"))
    assert [finding.block_id for finding in other_report.export_blockers(confirmed)] == [_OVERSIGHT, _STRATEGY]


def test_missing_locator_and_partial_support_request_evidence(replay: _ReplayInputs) -> None:
    unlocated = replay.locators.copy()
    unlocated.pop(replay.mapping[0].material_ids[0])
    partial = replay.mapping[1].model_copy(update={"disposition": "partially_supported"})
    task = prepare_board_statement(
        replay.report, report_id=_REPORT_ID, dossiers=replay.dossiers,
        mapping=(replay.mapping[0], partial, replay.mapping[2]), locators=unlocated,
        sufficient_user_blocks=_SUFFICIENT_USER_BLOCKS,
    )
    assert [(finding.block_id, finding.status) for finding in task.export_blockers()] == [
        (_OVERSIGHT, "missing"), (_STRATEGY, "missing"),
    ]
    for block_id in (_OVERSIGHT, _STRATEGY):
        with pytest.raises(ValueError, match="^missing$"):
            task.prompt(block_id)
    assert task.diagnose()[2].can_draft


def test_text_without_a_sufficient_answer_still_leaves_an_obligation_missing(replay: _ReplayInputs) -> None:
    task = prepare_board_statement(
        replay.report, report_id=_REPORT_ID, dossiers=replay.dossiers, mapping=replay.mapping,
        locators=replay.locators, sufficient_user_blocks=frozenset(),
    )
    assert task.diagnose()[2].status == "missing"
    with pytest.raises(ValueError, match="^missing$"):
        task.prompt(_PROGRESS)


def test_no_routed_files_uses_structured_answers_without_mapping(replay: _ReplayInputs) -> None:
    task = prepare_board_statement(
        replay.report, report_id=_REPORT_ID, dossiers=(replay.dossiers[2],), mapping=(),
        locators=replay.locators, sufficient_user_blocks=_SUFFICIENT_USER_BLOCKS,
    )
    assert [finding.status for finding in task.diagnose()] == ["missing", "missing", "user_statement"]
    assert "董事會於 2024 年批准三項可量化目標" in task.prompt(_PROGRESS)[1]


def test_conflict_cannot_be_resolved_by_batch_confirmation(replay: _ReplayInputs) -> None:
    report = replay.report.model_copy(deep=True)
    oversight = next(item for item in report.intakeItems if item.key == "board_statement.q_oversight")
    oversight.answer = "工作小組每年向董事會提交一次書面匯報。"
    task = prepare_board_statement(
        report, report_id=_REPORT_ID, dossiers=replay.dossiers, mapping=replay.mapping,
        locators=replay.locators, sufficient_user_blocks=_SUFFICIENT_USER_BLOCKS,
        conflicting_blocks=frozenset({_OVERSIGHT}),
    )
    findings = task.diagnose()
    assert findings[0].status == "conflict"
    assert findings[0].citations[1].locator == "docx:paragraph:25"
    assert task.export_blockers(task.confirm(_pending(findings))) == findings[:1]
    with pytest.raises(ValueError, match="^conflict$"):
        task.prompt(_OVERSIGHT)


def test_source_revision_only_reopens_affected_carrier(replay: _ReplayInputs, tmp_path: Path) -> None:
    original = _task(replay)
    findings = original.diagnose()
    confirmations = original.confirm(_pending(findings))
    oversight = original.validate_proposal(
        _OVERSIGHT, _host_paragraph("工作小組每半年向董事會提交書面匯報，內容包括目標進度和重大事項。"),
    )
    progress = original.validate_proposal(
        _PROGRESS, _host_paragraph("董事會每年 9 月檢討目標進度，並可按業務發展調整目標。"),
    )
    document = Document(replay.paths[_OVERSIGHT_DOC])
    paragraph = document.paragraphs[24]
    assert "每半年" in paragraph.text
    paragraph.text = paragraph.text.replace("每半年", "每季")
    changed_path = tmp_path / _OVERSIGHT_DOC
    document.save(changed_path)
    revised, locations = _located_dossier(
        changed_path, _BOARD_SCOPE, (6, 25, 26), source_id=replay.dossiers[0].source_revision.source_id,
    )
    current = prepare_board_statement(
        replay.report, report_id=_REPORT_ID, dossiers=(revised, *replay.dossiers[1:]),
        mapping=replay.mapping, locators=replay.locators | locations, sufficient_user_blocks=_SUFFICIENT_USER_BLOCKS,
    )
    after = current.diagnose(confirmations)
    assert [finding.status for finding in after] == ["pending_confirmation", "confirmed", "user_statement"]
    assert current.export_blockers(confirmations) == after[:1]
    assert after[1].basis_fingerprint == findings[1].basis_fingerprint
    assert "工作小組每季向董事會提交書面匯報" in current.prompt(_OVERSIGHT)[1]
    with pytest.raises(ValueError, match="^confirmation_evidence_changed$"):
        current.confirm(_pending(findings))
    with pytest.raises(ValueError, match="^proposal_evidence_changed$"):
        current.require_current_proposal(oversight)
    current.require_current_proposal(progress)
    assert current.export_blockers(current.confirm(_pending(after), confirmed=confirmations)) == ()


def test_report_period_changes_confirmation_basis_but_label_does_not(replay: _ReplayInputs) -> None:
    original = _task(replay)
    confirmed = original.confirm(_pending(original.diagnose()))
    report = replay.report.model_copy(deep=True)
    report.fields["reporting_year"].label = "披露年度"
    assert _task(replace(replay, report=report)).export_blockers(confirmed) == ()
    report.fields["reporting_year"].value = 2026
    assert [finding.block_id for finding in _task(replace(replay, report=report)).export_blockers(confirmed)] == [
        _OVERSIGHT, _STRATEGY,
    ]


def test_mapping_rejects_evidence_from_another_chapter(replay: _ReplayInputs) -> None:
    foreign_mapping = replay.mapping[0].model_copy(update={"material_ids": (replay.dossiers[2].materials[0].material_id,)})
    with pytest.raises(MappingDecisionError):
        prepare_board_statement(
            replay.report, report_id=_REPORT_ID, dossiers=replay.dossiers,
            mapping=(foreign_mapping, *replay.mapping[1:]), locators=replay.locators,
            sufficient_user_blocks=_SUFFICIENT_USER_BLOCKS,
        )


def test_host_cannot_set_target_or_draft_with_another_chapters_fact(replay: _ReplayInputs) -> None:
    task = _task(replay)
    with pytest.raises(ValueError, match="^block_outside_chapter$"):
        task.prompt("company_intro.body")
    with pytest.raises(ValueError, match="extra_forbidden"):
        task.validate_proposal(_OVERSIGHT, '{"blockId":"company_intro.body","variants":[]}')
    with pytest.raises(ValueError, match="expected_one_paragraph_without_title"):
        task.validate_proposal(_OVERSIGHT, '{"variants":[]}')
    with pytest.raises(GuardrailViolation) as rejected:
        task.validate_proposal(
            _OVERSIGHT, _host_paragraph("董事會在監管議程中審閱出貨不良率 38 ppm，並檢討有關結果。"),
        )
    assert "unsupported_numeric_claim" in {issue.key for issue in rejected.value.issues}
