# ABOUTME(en): Verify the local plugin's real file, generation, review, and Word delivery boundary.
# ABOUTME(en): Host outputs replay deterministic synthetic facts through the production parser and guards.
from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

from docx import Document
import pytest

from plugin_acceptance import (
    FOREIGN_DOC,
    OVERSIGHT,
    OVERSIGHT_DOC,
    PROGRESS,
    STRATEGY,
    STRATEGY_DOC,
    seed_jinli_plugin_workspace,
)
from sustainability_desk.contract.knowledge_packages import load_knowledge_package
from sustainability_desk.contract.models import Inline
from sustainability_desk.contract.stored_report_state import StoredReportStateV4
from sustainability_desk.llm.generation_guardrails import GuardrailViolation
from sustainability_desk.plugin_integration.report_session import (
    ExportBlocked,
    ReportSession,
    ReportSessionError,
    ReportSessionView,
)
from sustainability_desk.plugin_workspace._section_edits import ParagraphEdit
from sustainability_desk.plugin_workspace.review import (
    BoardEvidenceSelection,
    EvidenceLocation,
)
from sustainability_desk.plugin_workspace.workspace import (
    WorkspaceRevisionConflict,
    WorkspaceSourceChanged,
)

_PARAGRAPHS = {
    OVERSIGHT: "工作小組每半年向董事會提交書面匯報，內容包括目標進度和重大事項。",
    STRATEGY: "董事會確立合規營運、綠色製造及以人為本的管理方針，並審視重要性評估結果。",
    PROGRESS: "董事會每年 9 月檢討目標進度，並可按業務發展調整目標。",
}
_CHAPTER = "board_statement"


def _response(text: str) -> str:
    return json.dumps({"variants": [{"content": text}]}, ensure_ascii=False)


def _pending(view: ReportSessionView) -> frozenset[str]:
    return frozenset(
        item.basis_fingerprint
        for item in view.findings
        if item.status == "pending_confirmation" and item.basis_fingerprint is not None
    )


def _draft(session: ReportSession, revision: UUID) -> ReportSessionView:
    for block_id, text in _PARAGRAPHS.items():
        request = session.prepare_paragraph(revision, block_id)
        assert request.revision == revision and request.block_id == block_id
        view = session.apply_paragraph(revision, block_id, _response(text))
        revision = view.workspace.revision
    return view


def test_formal_word_uses_the_drafted_and_human_edited_saved_revision(
    tmp_path: Path,
) -> None:
    session = ReportSession(tmp_path)
    source_view = seed_jinli_plugin_workspace(tmp_path)
    assert [item.status for item in source_view.findings] == [
        "pending_confirmation",
        "pending_confirmation",
        "user_statement",
    ]
    assert "board_statement.q_oversight" not in source_view.workspace.state.intakeItems
    assert (
        "board_statement.q_progress_review" in source_view.workspace.state.intakeItems
    )
    finding = source_view.findings[0]
    citation = finding.citations[1]
    prompt = session.prepare_paragraph(source_view.workspace.revision, OVERSIGHT)
    assert source_view.evidence_sources[citation.revision.source_id] == OVERSIGHT_DOC
    assert (
        source_view.excerpts[citation.revision.source_id][citation.locator]
        in prompt.user
    )
    for hidden in (
        OVERSIGHT_DOC,
        FOREIGN_DOC,
        citation.locator,
        citation.revision.source_sha256,
        str(citation.revision.source_id),
    ):
        assert hidden not in prompt.system + prompt.user

    with pytest.raises(GuardrailViolation):
        session.apply_paragraph(
            source_view.workspace.revision,
            OVERSIGHT,
            _response("董事會在監管議程中審閱出貨不良率 38 ppm，並檢討有關結果。"),
        )
    assert session.read().workspace.revision == source_view.workspace.revision
    draft = _draft(session, source_view.workspace.revision)
    assert _pending(draft) == _pending(source_view)
    assert not draft.export_ready
    with pytest.raises(ExportBlocked) as before_review:
        session.export_word(draft.workspace.revision)
    assert before_review.value.view.findings == draft.findings
    assert not tuple(tmp_path.glob("sustainability-report-*.docx"))
    with pytest.raises(ReportSessionError, match="confirmation_evidence_changed"):
        session.confirm_evidence(
            draft.workspace.revision, frozenset({next(iter(_pending(draft)))})
        )

    reviewed = session.confirm_evidence(draft.workspace.revision, _pending(draft))
    assert [item.status for item in reviewed.findings] == [
        "confirmed",
        "confirmed",
        "user_statement",
    ]
    edited_text = "工作小組每半年就環境、社會及管治事宜向董事會提交書面匯報。"
    edited = session.apply_editor_edit(
        reviewed.workspace.revision,
        _CHAPTER,
        (
            ParagraphEdit(
                block_id=OVERSIGHT, content=(Inline(kind="text", text=edited_text),)
            ),
        ),
    )
    assert edited.export_ready
    assert edited.workspace.edited_block_ids == {OVERSIGHT}
    assert edited.workspace.state.tableBlocks == source_view.workspace.state.tableBlocks
    reopened = ReportSession(tmp_path).read()
    assert reopened.workspace == edited.workspace
    assert reopened.findings == reviewed.findings
    with pytest.raises(ReportSessionError, match="manual_edit_requires_review"):
        session.apply_paragraph(
            edited.workspace.revision, OVERSIGHT, _response(_PARAGRAPHS[OVERSIGHT])
        )
    with pytest.raises(WorkspaceRevisionConflict):
        session.export_word(reviewed.workspace.revision)

    delivery = session.export_word(reopened.workspace.revision)
    assert (tmp_path / delivery.relative_path).read_bytes() == delivery.content
    document = Document(BytesIO(delivery.content))
    rendered = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert edited_text in rendered and _PARAGRAPHS[OVERSIGHT] not in rendered
    assert _PARAGRAPHS[STRATEGY] in rendered and _PARAGRAPHS[PROGRESS] in rendered
    assert OVERSIGHT_DOC not in rendered and "docx:paragraph:" not in rendered
    assert document.tables
    with ZipFile(BytesIO(delivery.content)) as archive:
        assert b"PAGEREF" in archive.read("word/document.xml")


def test_changed_source_reopens_its_confirmation_and_rejects_old_paragraph(
    tmp_path: Path,
) -> None:
    session = ReportSession(tmp_path)
    source_view = seed_jinli_plugin_workspace(tmp_path)
    draft = _draft(session, source_view.workspace.revision)
    confirmed = session.confirm_evidence(draft.workspace.revision, _pending(draft))
    document_path = tmp_path / OVERSIGHT_DOC
    document = Document(document_path)
    assert "每半年" in document.paragraphs[24].text
    document.paragraphs[24].text = document.paragraphs[24].text.replace(
        "每半年", "每季"
    )
    document.save(document_path)

    stale = session.read()
    assert stale.workspace.revision == confirmed.workspace.revision
    assert not stale.export_ready
    assert [item.status for item in stale.findings] == [
        "conflict",
        "confirmed",
        "user_statement",
    ]
    assert "selected_source_changed" in {
        issue.code for issue in stale.diagnostics.issues
    }
    with pytest.raises(WorkspaceSourceChanged):
        session.prepare_paragraph(stale.workspace.revision, OVERSIGHT)
    with pytest.raises(ExportBlocked):
        session.export_word(stale.workspace.revision)

    refreshed = session.refresh_sources(stale.workspace.revision)
    assert [item.status for item in refreshed.findings] == [
        "pending_confirmation",
        "confirmed",
        "user_statement",
    ]
    assert len(_pending(refreshed)) == 1
    with pytest.raises(WorkspaceRevisionConflict):
        session.apply_paragraph(
            stale.workspace.revision, OVERSIGHT, _response(_PARAGRAPHS[OVERSIGHT])
        )
    fresh_review = session.confirm_evidence(
        refreshed.workspace.revision, _pending(refreshed)
    )
    assert not fresh_review.export_ready
    assert [
        (item.code, item.blockId)
        for item in fresh_review.diagnostics.issues
        if item.level == "block"
    ] == [
        ("board_paragraph_stale", OVERSIGHT),
    ]
    new_text = _PARAGRAPHS[OVERSIGHT].replace("每半年", "每季")
    changed = session.apply_paragraph(
        fresh_review.workspace.revision, OVERSIGHT, _response(new_text)
    )
    assert changed.export_ready


def test_verified_locations_and_human_conflict_survive_model_mapping(
    tmp_path: Path,
) -> None:
    session = ReportSession(tmp_path)
    baseline = seed_jinli_plugin_workspace(tmp_path)
    revision = baseline.workspace.revision
    excerpts = session.inspect_source(
        revision, OVERSIGHT_DOC, first_ordinal=25, limit=2
    )
    assert excerpts[0].ordinal == 25 and "向董事會提交書面匯報" in excerpts[0].text
    with pytest.raises(ReportSessionError, match="source_not_selected"):
        session.apply_file_evidence(
            revision,
            {
                OVERSIGHT: (
                    EvidenceLocation(relative_path="other.docx", ordinals=(1,)),
                ),
            },
        )
    with pytest.raises(ReportSessionError, match="invalid_evidence_location"):
        session.apply_file_evidence(
            revision,
            {
                OVERSIGHT: (
                    EvidenceLocation(relative_path=OVERSIGHT_DOC, ordinals=(1000,)),
                ),
            },
        )
    assert session.read().workspace.revision == revision

    selection = BoardEvidenceSelection(
        citations_by_block=baseline.workspace.board_review.selection.citations_by_block,
        conflicting_blocks=frozenset({OVERSIGHT}),
    )
    conflict = session.save_evidence(revision, selection)
    mapped = session.apply_file_evidence(conflict.workspace.revision, {OVERSIGHT: ()})
    assert [item.status for item in mapped.findings] == [
        "conflict",
        "pending_confirmation",
        "user_statement",
    ]
    after_other = session.confirm_evidence(mapped.workspace.revision, _pending(mapped))
    assert not after_other.export_ready
    with pytest.raises(ReportSessionError, match="evidence_conflict"):
        session.prepare_paragraph(after_other.workspace.revision, OVERSIGHT)


def test_reselect_recovers_from_moved_sources_without_inheriting_evidence(
    tmp_path: Path,
) -> None:
    session = ReportSession(tmp_path)
    initial = seed_jinli_plugin_workspace(tmp_path)
    draft = _draft(session, initial.workspace.revision)
    confirmed = session.confirm_evidence(draft.workspace.revision, _pending(draft))
    assert confirmed.export_ready

    (tmp_path / FOREIGN_DOC).unlink()
    assert not session.read().export_ready
    retained = session.reselect_sources(
        confirmed.workspace.revision, (OVERSIGHT_DOC, STRATEGY_DOC)
    )
    assert retained.export_ready
    assert retained.findings == confirmed.findings

    renamed = "renamed.docx"
    document = tmp_path / OVERSIGHT_DOC
    document.rename(tmp_path / renamed)
    with pytest.raises(WorkspaceSourceChanged):
        session.refresh_sources(retained.workspace.revision)
    large = tmp_path / "large.txt"
    large.write_text("資" * 12_001, encoding="utf-8")
    detached = session.reselect_sources(
        retained.workspace.revision, (renamed, STRATEGY_DOC, large.name)
    )
    assert [item.status for item in detached.findings] == [
        "missing",
        "confirmed",
        "user_statement",
    ]
    assert (
        detached.workspace.state.generatedBlocks
        == retained.workspace.state.generatedBlocks
    )
    assert detached.findings[1:] == retained.findings[1:]
    with pytest.raises(ReportSessionError, match="evidence_excerpt_too_large"):
        session.inspect_source(detached.workspace.revision, large.name, limit=1)

    (tmp_path / renamed).rename(document)
    reattached = session.reselect_sources(
        detached.workspace.revision, (OVERSIGHT_DOC, STRATEGY_DOC)
    )
    assert reattached.findings[0].status == "missing"
    linked = session.apply_file_evidence(
        reattached.workspace.revision,
        {
            OVERSIGHT: initial.workspace.board_review.selection.citations_by_block[
                OVERSIGHT
            ]
        },
    )
    assert linked.findings[0].status == "pending_confirmation"
    assert (
        linked.findings[0].basis_fingerprint != confirmed.findings[0].basis_fingerprint
    )
    assert linked.findings[1:] == confirmed.findings[1:]
    assert not linked.export_ready


def test_incomplete_structured_inputs_and_report_keep_formal_delivery_closed(
    tmp_path: Path,
) -> None:
    session = ReportSession(tmp_path)
    view = session.initialize(
        StoredReportStateV4(version=4), package=load_knowledge_package("hkex_zh_hant")
    )
    assert view.diagnostics.blocking
    assert all(item.status == "missing" for item in view.findings)
    with pytest.raises(ExportBlocked):
        session.export_word(view.workspace.revision)
    assert not tuple(tmp_path.glob("sustainability-report-*.docx"))
