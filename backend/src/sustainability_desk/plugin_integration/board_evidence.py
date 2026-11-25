# ABOUTME(en): Convert verified local board statement locations into existing file and mapping contracts.
# ABOUTME(en): Exact snippets remain distinct from structured human answers.
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
from uuid import UUID, uuid5
from zipfile import BadZipFile

from docx import Document
from lxml.etree import XMLSyntaxError

from sustainability_desk.contract.models import (
    ExplicitGenerationEvidenceSelector,
    Report,
)
from sustainability_desk.contract.visibility import visible
from sustainability_desk.material.intake.file_agent_contract import (
    FileDossier,
    FileMaterial,
    FileSourceRevision,
    file_dossier_fingerprint,
)
from sustainability_desk.material.mapping.decisions import BlockMaterialDecisionDraft
from sustainability_desk.plugin_tasks.board_statement import (
    BoardStatementDefinition,
    BoardStatementTask,
    prepare_board_statement,
)
from sustainability_desk.plugin_workspace.review import BoardEvidenceSelection
from sustainability_desk.plugin_workspace.workspace import WorkspaceReport

MAX_EVIDENCE_EXCERPT_CHARS = 12_000


class EvidenceLocationError(ValueError):
    """A selected source or exact location could not be used."""

    def __init__(self, code: str) -> None:
        """Expose a stable code to local adapters."""
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class EvidenceExcerpt:
    """One nonblank excerpt at its stable one-based document location."""

    ordinal: int
    locator: str
    text: str


@dataclass(frozen=True)
class PreparedBoardEvidence:
    """Board task paired with human-only source locations and text."""

    task: BoardStatementTask
    source_paths: dict[UUID, str]
    excerpts: dict[UUID, dict[str, str]]


def source_excerpts(relative_path: str, content: bytes) -> tuple[EvidenceExcerpt, ...]:
    """Read exact DOCX body paragraphs or UTF-8 text line numbers from frozen bytes."""
    extension = PurePosixPath(relative_path).suffix.lower()
    try:
        if extension == ".docx":
            values = (
                paragraph.text for paragraph in Document(BytesIO(content)).paragraphs
            )
            kind = "docx:paragraph"
        elif extension in {".md", ".txt"}:
            values = iter(content.decode("utf-8-sig").splitlines())
            kind = "text:line"
        else:
            raise EvidenceLocationError("unsupported_evidence_file")
        return tuple(
            EvidenceExcerpt(ordinal, f"{kind}:{ordinal}", text)
            for ordinal, text in enumerate(values, start=1)
            if text.strip()
        )
    except EvidenceLocationError:
        raise
    except (BadZipFile, ValueError, KeyError, XMLSyntaxError) as exc:
        raise EvidenceLocationError("invalid_evidence_file") from exc


def _structured_answers(
    report: Report, chapter: BoardStatementDefinition
) -> frozenset[str]:
    answers = {
        item.key
        for item in report.intakeItems
        if visible(item, report)
        and item.kind == "text"
        and isinstance(item.answer, str)
        and item.answer.strip()
        and (item.maxChars is None or len(item.answer) <= item.maxChars)
    }
    supported: set[str] = set()
    for block in report.iter_blocks():
        if block.id not in chapter.block_ids or block.generation is None:
            continue
        selector = block.generation.inputs.evidence
        if (
            isinstance(selector, ExplicitGenerationEvidenceSelector)
            and selector.intakeItems
            and answers.issuperset(selector.intakeItems)
        ):
            supported.add(block.id)
    return frozenset(supported)


def prepare_board_evidence(
    snapshot: WorkspaceReport,
    chapter: BoardStatementDefinition,
    selection: BoardEvidenceSelection,
    documents: Mapping[str, tuple[EvidenceExcerpt, ...]],
    *,
    unavailable_paths: frozenset[str] = frozenset(),
) -> PreparedBoardEvidence:
    """Build the board task from selected, source-verified text passages."""
    if not set(chapter.block_ids).issuperset(
        selection.citations_by_block.keys() | selection.conflicting_blocks
    ):
        raise EvidenceLocationError("evidence_outside_chapter")
    source_refs = {source.relative_path: source for source in snapshot.sources}
    excerpts_by_path = {
        path: {excerpt.ordinal: excerpt for excerpt in excerpts}
        for path, excerpts in documents.items()
    }
    decisions: list[BlockMaterialDecisionDraft] = []
    materials_by_source: dict[str, dict[UUID, FileMaterial]] = {}
    source_paths: dict[UUID, str] = {}
    excerpts_by_source: dict[UUID, dict[str, str]] = {}
    locators: dict[UUID, str] = {}
    conflicts = set(selection.conflicting_blocks)
    for block_id in chapter.block_ids:
        material_ids: list[UUID] = []
        locations = selection.citations_by_block.get(block_id, ())
        if any(item.relative_path in unavailable_paths for item in locations):
            conflicts.add(block_id)
            locations = ()
        for location in locations:
            path = location.relative_path
            source = source_refs.get(path)
            if source is None or path not in excerpts_by_path:
                raise EvidenceLocationError("source_not_selected")
            source_id = source.evidence_source_id(snapshot.report_id)
            source_paths[source_id] = path
            for ordinal in location.ordinals:
                excerpt = excerpts_by_path[path].get(ordinal)
                if excerpt is None or len(excerpt.text) > MAX_EVIDENCE_EXCERPT_CHARS:
                    raise EvidenceLocationError("invalid_evidence_location")
                material_id = uuid5(source_id, excerpt.locator)
                if material_id in material_ids:
                    raise EvidenceLocationError("duplicate_evidence_locations")
                material_ids.append(material_id)
                materials_by_source.setdefault(path, {})[material_id] = FileMaterial(
                    material_id=material_id,
                    applicable_scope_ids=(chapter.scope.scope_id,),
                    content_markdown=excerpt.text,
                )
                locators[material_id] = excerpt.locator
                excerpts_by_source.setdefault(source_id, {})[excerpt.locator] = (
                    excerpt.text
                )
        decisions.append(
            BlockMaterialDecisionDraft(
                block_id=block_id,
                disposition="supported" if material_ids else "context_only",
                material_ids=tuple(material_ids),
                reason="Located source passages"
                if material_ids
                else "No adopted source passages",
            )
        )

    dossiers: list[FileDossier] = []
    for path, items in materials_by_source.items():
        revision = FileSourceRevision(
            source_id=source_refs[path].evidence_source_id(snapshot.report_id),
            source_sha256=source_refs[path].sha256,
            declaration_revision=1,
        )
        materials = tuple(items.values())
        reason = "Paragraph or line locations selected for this report"
        dossiers.append(
            FileDossier(
                source_revision=revision,
                relevance="relevant",
                relevance_reason=reason,
                materials=materials,
                dossier_fingerprint=file_dossier_fingerprint(
                    source_revision=revision,
                    relevance="relevant",
                    relevance_reason=reason,
                    materials=materials,
                    attention_items=(),
                ),
            )
        )

    task = prepare_board_statement(
        snapshot.report,
        report_id=snapshot.report_id,
        dossiers=tuple(dossiers),
        mapping=tuple(decisions),
        locators=locators,
        sufficient_user_blocks=_structured_answers(snapshot.report, chapter),
        conflicting_blocks=frozenset(conflicts),
    )
    return PreparedBoardEvidence(
        task=task, source_paths=source_paths, excerpts=excerpts_by_source
    )
