# ABOUTME(en): Own the local report actions shared by the editor, host model and Word delivery.
# ABOUTME(en): All edits, evidence decisions and exports are bound to the file workspace revision.
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from uuid import UUID

from sustainability_desk.contract.generation_results import apply_generation_results
from sustainability_desk.contract.knowledge_packages import (
    KnowledgePackage,
    knowledge_package_of,
    load_knowledge_package,
)
from sustainability_desk.contract.models import Block, Inline
from sustainability_desk.contract.stored_report_state import StoredReportStateV4, empty_stored_report_state
from sustainability_desk.diagnostics import Diagnostics, Issue, diagnose
from sustainability_desk.export.docx_renderer import render_final_docx
from sustainability_desk.export.format_profile import load_format_profile
from sustainability_desk.export.normalize_template import normalize_template
from sustainability_desk.plugin_integration.board_evidence import (
    MAX_EVIDENCE_EXCERPT_CHARS,
    EvidenceExcerpt,
    EvidenceLocationError,
    PreparedBoardEvidence,
    prepare_board_evidence,
    source_excerpts,
)
from sustainability_desk.llm.generation_plan import BlockMappedEvidence
from sustainability_desk.plugin_integration.chapter_evidence import ChapterEvidence, prepare_chapter_evidence
from sustainability_desk.plugin_integration.chapter_tasks import (
    Chapter, TableRowTask, accept_table, can_omit, draft_basis, paragraph_task, report_chapters, table_tasks,
)
from sustainability_desk.plugin_integration.report_inputs import (
    ReportInputPatch, apply_report_inputs, preparation_blockers, structured_context,
)
from sustainability_desk.plugin_tasks.board_statement import (
    BoardStatementDefinition,
    EvidenceFinding,
    board_statement_definition,
)
from sustainability_desk.plugin_workspace._section_edits import ParagraphEdit
from sustainability_desk.plugin_workspace.review import (
    BoardEvidenceSelection,
    EvidenceLocation,
)
from sustainability_desk.plugin_workspace.workspace import (
    ReportWorkspace,
    SectionCommit,
    WorkspaceReport,
    WorkspaceRevisionConflict,
    WorkspaceSourceChanged,
)


class ReportSessionError(ValueError):
    """A stable application error suitable for a plugin transport."""

    def __init__(self, code: str) -> None:
        """Keep the code separate from runtime or source details."""
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ReportSessionView:
    """Project the same saved version to the editor, diagnostics and delivery operation."""

    workspace: WorkspaceReport
    findings: tuple[EvidenceFinding, ...]
    evidence_sources: dict[UUID, str]
    excerpts: dict[UUID, dict[str, str]]
    diagnostics: Diagnostics
    chapter_evidence: dict[str, BlockMappedEvidence]
    stale_blocks: frozenset[str]

    @property
    def report_id(self) -> UUID:
        """Return the stable local report identity."""
        return self.workspace.report_id

    @property
    def export_ready(self) -> bool:
        """Require existing formal diagnostics and plugin evidence to both be clear."""
        return not self.diagnostics.blocking and all(
            not finding.blocks_formal_export for finding in self.findings
        )


class ExportBlocked(ReportSessionError):
    """The editor and the export gate found the same unresolved checks."""

    def __init__(self, view: ReportSessionView) -> None:
        """Provide the current revision's diagnostics to the adapter."""
        super().__init__("export_blocked")
        self.view = view


@dataclass(frozen=True)
class ParagraphRequest:
    """Only the prompt for the selected carrier accompanies its revision and target."""

    revision: UUID
    block_id: str
    system: str
    user: str


@dataclass(frozen=True)
class WordDelivery:
    """The formal Word file saved in the selected workspace and its exact bytes."""

    relative_path: str
    content: bytes


@dataclass(frozen=True)
class _Review:
    board: PreparedBoardEvidence
    chapters: ChapterEvidence
    changed_paths: frozenset[str]
    unlocated_paths: frozenset[str]


class ReportSession:
    """Operate on one explicitly chosen local report root."""

    def __init__(self, root: Path) -> None:
        """Anchor all proof and delivery operations to the selected directory."""
        self._workspace = ReportWorkspace(root)

    def initialize(
        self,
        state: StoredReportStateV4,
        *,
        package: KnowledgePackage,
        selected_paths: Sequence[str] = (),
        report_id: UUID | None = None,
    ) -> ReportSessionView:
        """Initialize the HKEX Traditional Chinese integration from trusted local inputs."""
        if package.id != "hkex_zh_hant":
            raise ReportSessionError("unsupported_knowledge_package")
        snapshot = self._workspace.initialize_report(
            state, package=package, selected_paths=selected_paths, report_id=report_id
        )
        return self._view(snapshot)

    def start(self, selected_paths: Sequence[str] = ()) -> ReportSessionView:
        """Start the currently supported HKEX Traditional Chinese report in an empty project."""
        self._check_source_types(selected_paths)
        return self.initialize(
            empty_stored_report_state(), package=load_knowledge_package("hkex_zh_hant"),
            selected_paths=selected_paths,
        )

    @staticmethod
    def _check_source_types(paths: Sequence[str]) -> None:
        if any(PurePosixPath(path).suffix.lower() not in {".docx", ".md", ".txt"} for path in paths):
            raise ReportSessionError("unsupported_evidence_file")

    def snapshot(self, revision: UUID | None = None) -> WorkspaceReport:
        """Use the current report or recheck the version supplied by the host."""
        return self._open(revision) if revision is not None else self._workspace.open()

    def save_inputs(self, revision: UUID, patch: ReportInputPatch) -> ReportSessionView:
        """Save only explicit facts accepted by the user and validated by the report contract."""
        state = apply_report_inputs(self._open(revision), patch)
        return self._view(self._workspace.commit_report_state(revision, state))

    def has_current_word(self, revision: UUID) -> bool:
        """Return whether this revision has a verified formal Word receipt."""
        return self._workspace.has_current_word(revision)

    def read(self) -> ReportSessionView:
        """Reopen saved prose and disclose changed originals as blockers."""
        return self._view(self._workspace.open())

    def inspect_source(
        self,
        base_revision: UUID,
        relative_path: str,
        *,
        first_ordinal: int = 1,
        limit: int = 20,
    ) -> tuple[EvidenceExcerpt, ...]:
        """Describe only an explicit range of one verified selected source."""
        if first_ordinal < 1 or not 1 <= limit <= 20:
            raise ReportSessionError("invalid_evidence_range")
        snapshot = self._open(base_revision)
        if relative_path not in {item.relative_path for item in snapshot.sources}:
            raise ReportSessionError("source_not_selected")
        data = self._workspace.read_source(base_revision, relative_path)
        end = first_ordinal + limit
        try:
            excerpts = tuple(
                item
                for item in source_excerpts(relative_path, data)
                if first_ordinal <= item.ordinal < end
            )
        except EvidenceLocationError as exc:
            raise ReportSessionError(exc.code) from exc
        if sum(len(item.text) for item in excerpts) > MAX_EVIDENCE_EXCERPT_CHARS:
            raise ReportSessionError("evidence_excerpt_too_large")
        return excerpts

    def save_evidence(
        self, base_revision: UUID, evidence: BoardEvidenceSelection
    ) -> ReportSessionView:
        """Replace evidence choices and human conflict assessments for this review."""
        snapshot = self._open(base_revision)
        self._require_active_evidence(snapshot, evidence.citations_by_block.keys() | evidence.conflicting_blocks)
        return self._save_evidence(snapshot, evidence)

    def apply_file_evidence(
        self,
        base_revision: UUID,
        citations_by_block: Mapping[str, tuple[EvidenceLocation, ...]],
        *,
        conflicts: frozenset[str] = frozenset(),
    ) -> ReportSessionView:
        """Update the supplied file choices and flag unresolved disagreements for review."""
        snapshot = self._open(base_revision)
        if not conflicts.issubset(citations_by_block):
            raise ReportSessionError("conflict_outside_selection")
        self._require_active_evidence(snapshot, citations_by_block.keys())
        selection = snapshot.board_review.selection
        updated = BoardEvidenceSelection(
            citations_by_block={**selection.citations_by_block, **citations_by_block},
            conflicting_blocks=selection.conflicting_blocks | conflicts,
        )
        return self._save_evidence(snapshot, updated)

    def resolve_evidence_conflict(self, base_revision: UUID, block_id: str) -> ReportSessionView:
        """Accept the present evidence choices after a human settles a flagged disagreement."""
        snapshot = self._open(base_revision)
        selection = snapshot.board_review.selection
        if block_id not in selection.conflicting_blocks:
            raise ReportSessionError("evidence_conflict_changed")
        self._require_active_evidence(snapshot, (block_id,))
        return self._save_evidence(snapshot, selection.model_copy(update={
            "conflicting_blocks": selection.conflicting_blocks - {block_id},
        }))

    def refresh_sources(self, base_revision: UUID) -> ReportSessionView:
        """Recheck the same approved originals and reopen only related evidence."""
        snapshot = self._workspace.refresh_selected_sources(base_revision)
        return self._view(snapshot)

    def reselect_sources(
        self, base_revision: UUID, selected_paths: Sequence[str]
    ) -> ReportSessionView:
        """Replace the local user's source selection and keep the saved draft."""
        self._check_source_types(selected_paths)
        return self._view(
            self._workspace.reselect_sources(base_revision, selected_paths)
        )

    def apply_editor_edit(
        self, base_revision: UUID, section_key: str, edits: tuple[ParagraphEdit, ...]
    ) -> ReportSessionView:
        """Save human-approved edits to visible paragraphs against the same evidence."""
        snapshot = self._open(base_revision)
        chapter = board_statement_definition(snapshot.report)
        bases = snapshot.board_review.paragraph_bases.copy()
        review = self._review(snapshot, chapter)
        board = review.board
        findings = {item.block_id: item for item in (*board.task.diagnose(), *review.chapters.findings)}
        active = {block.id: block for node in report_chapters(snapshot.report) for block in node.blocks}
        for edit in edits:
            finding = findings.get(edit.block_id)
            block = active.get(edit.block_id)
            if edit.block_id in chapter.block_ids:
                basis = finding.basis_fingerprint if finding else None
            elif block is not None:
                basis = draft_basis(
                    block, snapshot.report, review.chapters.mapped.get(block.id, BlockMappedEvidence()), finding,
                )
            else:
                continue
            if basis is None:
                bases.pop(edit.block_id, None)
            else:
                bases[edit.block_id] = basis
        saved = self._workspace.commit_section(
            SectionCommit(
                base_revision=base_revision,
                section_key=section_key,
                author="editor",
                edits=edits,
            ),
            board_review=snapshot.board_review.model_copy(
                update={"paragraph_bases": bases}
            ),
        )
        return self._view(saved)

    def prepare_paragraph(self, base_revision: UUID, block_id: str) -> ParagraphRequest:
        """Build a package-owned paragraph brief for the saved report and scoped evidence."""
        snapshot = self._open(base_revision)
        chapter = board_statement_definition(snapshot.report)
        review = self._review(snapshot, chapter)
        if block_id in chapter.block_ids:
            task = review.board.task
            self._require_draftable(task.diagnose(), block_id)
            system, user = task.prompt(block_id)
        else:
            self._require_writing_inputs(snapshot)
            _, block = self._chapter_block(snapshot, block_id)
            evidence = self._require_chapter_evidence(snapshot, block, review.chapters)
            system, user = paragraph_task(block_id, snapshot.report, evidence).prompt()
        return ParagraphRequest(base_revision, block_id, system, user)

    def apply_paragraph(
        self, base_revision: UUID, block_id: str, output: str | bytes
    ) -> ReportSessionView:
        """Validate one host response before committing the attributed paragraph draft."""
        snapshot = self._open(base_revision)
        chapter = board_statement_definition(snapshot.report)
        if block_id in snapshot.edited_block_ids:
            raise ReportSessionError("manual_edit_requires_review")
        review = self._review(snapshot, chapter)
        if block_id not in chapter.block_ids:
            self._require_writing_inputs(snapshot)
            target, block = self._chapter_block(snapshot, block_id)
            evidence = self._require_chapter_evidence(snapshot, block, review.chapters)
            result = paragraph_task(block_id, snapshot.report, evidence).accept(json.loads(output))
            return self._save_chapter_result(snapshot, target, block, review.chapters, result)
        task = review.board.task
        self._require_draftable(task.diagnose(), block_id)
        proposal = task.validate_proposal(block_id, output)
        task.require_current_proposal(proposal)
        bases = {
            **snapshot.board_review.paragraph_bases,
            block_id: proposal.basis_fingerprint,
        }
        saved = self._workspace.commit_section(
            SectionCommit(
                base_revision=base_revision,
                section_key=chapter.section_key,
                author="agent",
                edits=(
                    ParagraphEdit(
                        block_id=block_id,
                        content=(Inline(kind="text", text=proposal.content),),
                    ),
                ),
            ),
            board_review=snapshot.board_review.model_copy(
                update={"paragraph_bases": bases}
            ),
        )
        return self._view(saved)

    def confirm_evidence(
        self, base_revision: UUID, fingerprints: frozenset[str]
    ) -> ReportSessionView:
        """Confirm exactly the file evidence displayed in the editor's reviewed revision."""
        snapshot = self._open(base_revision)
        review = self._review(snapshot, board_statement_definition(snapshot.report))
        if not fingerprints:
            raise ReportSessionError("empty_confirmation")
        findings = (
            *review.board.task.diagnose(snapshot.board_review.confirmed_fingerprints),
            *review.chapters.findings,
        )
        pending = frozenset(
            item.basis_fingerprint for item in findings
            if item.status == "pending_confirmation" and item.basis_fingerprint
        )
        if fingerprints != pending:
            raise ReportSessionError("confirmation_evidence_changed")
        confirmed = pending | frozenset(
            item.basis_fingerprint for item in findings
            if item.status == "confirmed" and item.basis_fingerprint
        )
        updated = snapshot.board_review.model_copy(
            update={"confirmed_fingerprints": confirmed}
        )
        return self._view(self._workspace.save_board_review(base_revision, updated))

    def export_word(self, base_revision: UUID) -> WordDelivery:
        """Use the formal gate and production Word renderer on the reviewed saved version."""
        snapshot = self._open(base_revision)
        view = self._view(snapshot)
        if not view.export_ready:
            raise ExportBlocked(view)
        package = knowledge_package_of(snapshot.report)
        with TemporaryDirectory(prefix="sustainability-docx-") as directory:
            root = Path(directory)
            shell = normalize_template(
                package.base_template_path,
                root / "base.docx",
                profile=load_format_profile(package),
            )
            out = render_final_docx(snapshot.report, shell, root / "report.docx")
            content = out.read_bytes()
        return WordDelivery(
            self._workspace.publish_word(base_revision, content), content
        )

    def _open(self, expected: UUID) -> WorkspaceReport:
        snapshot = self._workspace.open()
        if snapshot.revision != expected:
            raise WorkspaceRevisionConflict("The saved report has changed")
        return snapshot

    def _save_evidence(
        self, snapshot: WorkspaceReport, selection: BoardEvidenceSelection
    ) -> ReportSessionView:
        selection = BoardEvidenceSelection.model_validate(selection.model_dump())
        self._review(
            snapshot, board_statement_definition(snapshot.report), selection=selection
        )
        updated = snapshot.board_review.model_copy(update={"selection": selection})
        return self._view(self._workspace.save_board_review(snapshot.revision, updated))

    @staticmethod
    def _require_active_evidence(snapshot: WorkspaceReport, block_ids: Collection[str]) -> None:
        active = {block.id for node in report_chapters(snapshot.report) for block in node.blocks}
        if not active.issuperset(block_ids):
            raise ReportSessionError("evidence_outside_chapter")

    @staticmethod
    def _chapter_block(snapshot: WorkspaceReport, block_id: str) -> tuple[Chapter, Block]:
        for chapter in report_chapters(snapshot.report):
            for block in chapter.blocks:
                if block.id == block_id:
                    return chapter, block
        raise ReportSessionError("block_outside_chapter")

    @staticmethod
    def _require_writing_inputs(snapshot: WorkspaceReport) -> None:
        if preparation_blockers(snapshot):
            raise ReportSessionError("required_inputs")

    @staticmethod
    def _require_chapter_evidence(
        snapshot: WorkspaceReport, block: Block, evidence: ChapterEvidence,
    ) -> BlockMappedEvidence:
        if any(finding.block_id == block.id and finding.status == "conflict" for finding in evidence.findings):
            raise ReportSessionError("evidence_conflict")
        mapped = evidence.mapped.get(block.id, BlockMappedEvidence())
        if can_omit(block, snapshot.report, mapped):
            raise ReportSessionError("no_applicable_content")
        if (
            block.generation and block.generation.producesConclusion is None
            and any(
                candidate.generation and candidate.generation.producesConclusion is not None
                and candidate.state not in {"ready", "omitted"}
                for chapter in report_chapters(snapshot.report) for candidate in chapter.blocks
            )
        ):
            raise ReportSessionError("prepare_assessment_conclusion_first")
        return mapped

    def prepare_table(self, revision: UUID, block_id: str) -> tuple[TableRowTask, ...]:
        """Freeze the assessment-derived row tasks against the current revision."""
        snapshot = self._open(revision)
        self._require_writing_inputs(snapshot)
        _, block = self._chapter_block(snapshot, block_id)
        review = self._review(snapshot, board_statement_definition(snapshot.report))
        return table_tasks(block, snapshot.report, self._require_chapter_evidence(snapshot, block, review.chapters))

    def apply_table(self, revision: UUID, block_id: str, rows: dict[str, dict]) -> ReportSessionView:
        """Validate and commit the exact rows planned from the current assessed topics."""
        snapshot = self._open(revision)
        self._require_writing_inputs(snapshot)
        chapter, block = self._chapter_block(snapshot, block_id)
        review = self._review(snapshot, board_statement_definition(snapshot.report))
        evidence = self._require_chapter_evidence(snapshot, block, review.chapters)
        result = accept_table(block, snapshot.report, table_tasks(block, snapshot.report, evidence), rows)
        return self._save_chapter_result(snapshot, chapter, block, review.chapters, result)

    def settle_omissions(self, revision: UUID) -> ReportSessionView:
        """Save contract-defined omissions without replacing existing human or model prose."""
        snapshot = self._open(revision)
        self._require_writing_inputs(snapshot)
        review = self._review(snapshot, board_statement_definition(snapshot.report))
        items = [
            {"blockId": block.id, "kind": "table" if block.type == "table" else "paragraph",
             "status": "omitted", "reason": "No applicable content under the report contract."}
            for chapter in report_chapters(snapshot.report) for block in chapter.blocks
            if block.state not in {"ready", "omitted"}
            and can_omit(block, snapshot.report, review.chapters.mapped.get(block.id, BlockMappedEvidence()))
            and not any(item.block_id == block.id and item.status == "conflict" for item in review.chapters.findings)
        ]
        if not items:
            return self._view(snapshot)
        state = self._generation_state(snapshot, items)
        return self._view(self._workspace.commit_report_state(revision, state))

    @staticmethod
    def _generation_state(snapshot: WorkspaceReport, items: list[dict]) -> StoredReportStateV4:
        return StoredReportStateV4.model_validate(apply_generation_results(
            snapshot.state.model_dump(mode="json", by_alias=True),
            tuple(item["blockId"] for item in items), items,
            package=knowledge_package_of(snapshot.report), allow_contract_omissions=True,
        ))

    def _save_chapter_result(
        self, snapshot: WorkspaceReport, chapter: Chapter, block: Block,
        evidence: ChapterEvidence, result: dict,
    ) -> ReportSessionView:
        state = self._generation_state(snapshot, [result])
        bases = snapshot.board_review.paragraph_bases.copy()
        bases[block.id] = draft_basis(
            block, snapshot.report, evidence.mapped.get(block.id, BlockMappedEvidence()),
            next((item for item in evidence.findings if item.block_id == block.id), None),
        )
        saved = self._workspace.commit_report_state(
            snapshot.revision, state, section_key=chapter.key,
            review=snapshot.board_review.model_copy(update={"paragraph_bases": bases}),
            generated_block_ids=frozenset({block.id}) if block.type == "paragraph" else frozenset(),
        )
        return self._view(saved)

    @staticmethod
    def _require_draftable(
        findings: tuple[EvidenceFinding, ...], block_id: str
    ) -> None:
        for finding in findings:
            if finding.block_id == block_id:
                if not finding.can_draft:
                    raise ReportSessionError(f"evidence_{finding.status}")
                return
        raise ReportSessionError("block_outside_chapter")

    def _review(
        self,
        snapshot: WorkspaceReport,
        chapter: BoardStatementDefinition,
        *,
        selection: BoardEvidenceSelection | None = None,
        allow_unavailable: bool = False,
    ) -> _Review:
        selection = (
            selection if selection is not None else snapshot.board_review.selection
        )
        active = {block.id for node in report_chapters(snapshot.report) for block in node.blocks}
        selection = BoardEvidenceSelection(
            citations_by_block={key: value for key, value in selection.citations_by_block.items() if key in active},
            conflicting_blocks=selection.conflicting_blocks & active,
        )
        changed_paths = self._workspace.changed_selected_sources(snapshot.revision)
        if changed_paths and not allow_unavailable:
            raise WorkspaceSourceChanged(sorted(changed_paths)[0])

        paths = {
            location.relative_path
            for locations in selection.citations_by_block.values()
            for location in locations
        }
        if not paths.issubset(source.relative_path for source in snapshot.sources):
            raise ReportSessionError("source_not_selected")
        unlocated_paths: set[str] = set()
        documents: dict[str, tuple[EvidenceExcerpt, ...]] = {}
        for path in paths - changed_paths:
            try:
                items = source_excerpts(
                    path, self._workspace.read_source(snapshot.revision, path)
                )
                documents[path] = items
            except WorkspaceSourceChanged:
                if not allow_unavailable:
                    raise
                changed_paths |= {path}
            except EvidenceLocationError as exc:
                if not allow_unavailable:
                    raise ReportSessionError(exc.code) from exc
                unlocated_paths.add(path)

        if allow_unavailable:
            available_positions = {
                path: {
                    item.ordinal
                    for item in items
                    if len(item.text) <= MAX_EVIDENCE_EXCERPT_CHARS
                }
                for path, items in documents.items()
            }
            unlocated_paths.update(
                location.relative_path
                for choices in selection.citations_by_block.values()
                for location in choices
                if location.relative_path in available_positions
                and not available_positions[location.relative_path].issuperset(
                    location.ordinals
                )
            )
        try:
            board_ids = frozenset(chapter.block_ids)
            board_selection = BoardEvidenceSelection(
                citations_by_block={key: value for key, value in selection.citations_by_block.items() if key in board_ids},
                conflicting_blocks=selection.conflicting_blocks & board_ids,
            )
            chapter_selection = BoardEvidenceSelection(
                citations_by_block={key: value for key, value in selection.citations_by_block.items() if key not in board_ids},
                conflicting_blocks=selection.conflicting_blocks - board_ids,
            )
            unusable = frozenset(changed_paths | unlocated_paths)
            board = prepare_board_evidence(
                snapshot,
                chapter,
                board_selection,
                documents,
                unavailable_paths=unusable,
            )
            chapters = prepare_chapter_evidence(snapshot, chapter_selection, documents, unusable)
        except EvidenceLocationError as exc:
            raise ReportSessionError(exc.code) from exc
        return _Review(board, chapters, frozenset(changed_paths), frozenset(unlocated_paths))

    def _view(self, snapshot: WorkspaceReport) -> ReportSessionView:
        chapter = board_statement_definition(snapshot.report)
        review = self._review(snapshot, chapter, allow_unavailable=True)
        board = review.board
        board_findings = board.task.diagnose(snapshot.board_review.confirmed_fingerprints)
        findings = (*board_findings, *review.chapters.findings)
        diagnostics = diagnose(
            snapshot.report,
            stored_state=snapshot.state,
            structured_input_context=structured_context(snapshot),
        )
        if review.changed_paths:
            diagnostics.issues.append(
                Issue(
                    level="block",
                    code="selected_source_changed",
                    message="A selected original has changed.",
                )
            )
        if review.unlocated_paths:
            diagnostics.issues.append(
                Issue(
                    level="block",
                    code="invalid_evidence_location",
                    message="A saved evidence location is unavailable.",
                )
            )
        stale: set[str] = set()
        for finding in board_findings:
            if finding.can_draft:
                block = snapshot.state.generatedBlocks.get(finding.block_id)
                if block is None or not any(
                    inline.text and inline.text.strip()
                    for inline in block.content or ()
                ):
                    diagnostics.issues.append(
                        Issue(
                            level="block",
                            code="board_paragraph_missing",
                            message="The board statement is incomplete.",
                            blockId=finding.block_id,
                        )
                    )
                elif (
                    snapshot.board_review.paragraph_bases.get(finding.block_id)
                    != finding.basis_fingerprint
                ):
                    stale.add(finding.block_id)
                    diagnostics.issues.append(
                        Issue(
                            level="block",
                            code="board_paragraph_stale",
                            message="The paragraph must be checked against current evidence.",
                            blockId=finding.block_id,
                        )
                    )
        saved_bases = snapshot.board_review.paragraph_bases
        chapter_findings = {item.block_id: item for item in review.chapters.findings}
        for node in report_chapters(snapshot.report):
            for block in node.blocks:
                if block.id in chapter.block_ids or block.state != "ready":
                    continue
                finding = chapter_findings.get(block.id)
                basis = saved_bases.get(block.id)
                if basis is None and finding is None:
                    continue
                mapped = review.chapters.mapped.get(block.id, BlockMappedEvidence())
                if basis != draft_basis(block, snapshot.report, mapped, finding):
                    stale.add(block.id)
                    diagnostics.issues.append(Issue(
                        level="block", code="chapter_draft_stale", blockId=block.id,
                        message="The draft needs review against the current inputs.",
                    ))
        if any(block.layoutAssetIds for block in snapshot.state.imageBlocks.values()):
            diagnostics.issues.append(
                Issue(
                    level="block",
                    code="layout_assets_unavailable",
                    message="Placed images are unavailable in this workspace.",
                )
            )
        excerpts = {source: dict(locations) for source, locations in board.excerpts.items()}
        for source, locations in review.chapters.excerpts.items():
            excerpts.setdefault(source, {}).update(locations)
        return ReportSessionView(
            snapshot, findings, board.source_paths | review.chapters.source_paths,
            excerpts, diagnostics, review.chapters.mapped, frozenset(stale),
        )
