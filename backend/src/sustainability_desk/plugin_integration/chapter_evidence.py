# ABOUTME(en): Resolves document locations into adopted passages for non-board generation tasks.
# ABOUTME(en): The mandatory board statement keeps its own evidence-sufficiency policy.
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid5

from sustainability_desk.contract.compiled_definition import load_compiled_report_definition
from sustainability_desk.contract.knowledge_packages import knowledge_package_of
from sustainability_desk.contract.report_values import resolve_report_ref
from sustainability_desk.contract.structured_inputs import canonical_json_sha256
from sustainability_desk.llm.generation_plan import BlockMappedEvidence
from sustainability_desk.material.intake.file_agent_contract import FileMaterial, FileSourceRevision
from sustainability_desk.material.mapping.decisions import BlockMaterialDecision
from sustainability_desk.material.mapping.scope import assemble_mapping_tasks
from sustainability_desk.plugin_integration.board_evidence import (
    MAX_EVIDENCE_EXCERPT_CHARS, EvidenceExcerpt, EvidenceLocationError,
)
from sustainability_desk.plugin_tasks.board_statement import EvidenceFinding, FileCitation
from sustainability_desk.plugin_workspace.review import BoardEvidenceSelection
from sustainability_desk.plugin_workspace.workspace import WorkspaceReport


@dataclass(frozen=True)
class ChapterEvidence:
    """The typed writing input and the locations shown only to the reviewer."""

    mapped: dict[str, BlockMappedEvidence]
    findings: tuple[EvidenceFinding, ...]
    source_paths: dict[UUID, str]
    excerpts: dict[UUID, dict[str, str]]


def prepare_chapter_evidence(
    snapshot: WorkspaceReport,
    selection: BoardEvidenceSelection,
    documents: Mapping[str, tuple[EvidenceExcerpt, ...]],
    unavailable: frozenset[str],
) -> ChapterEvidence:
    """Bind each adoption to the selected version of its original and compiled task."""
    active_ids = selection.citations_by_block.keys() | selection.conflicting_blocks
    if not active_ids:
        return ChapterEvidence({}, (), {}, {})
    package = knowledge_package_of(snapshot.report)
    assembly = assemble_mapping_tasks(
        load_compiled_report_definition(package), active_block_ids=frozenset(active_ids)
    )
    scopes = {task.block_id: scope.scope_id for scope in assembly.scopes for task in scope.block_tasks}
    sources = {src.relative_path: src for src in snapshot.sources}
    by_location = {path: {item.ordinal: item for item in items} for path, items in documents.items()}
    mapped: dict[str, BlockMappedEvidence] = {}
    findings = []
    source_paths = {}
    raw_excerpts: dict[UUID, dict[str, str]] = {}
    for block in sorted(active_ids & scopes.keys()):
        selection_for_block = selection.citations_by_block.get(block, ())
        if any(item.relative_path in unavailable for item in selection_for_block):
            findings.append(EvidenceFinding(block, "conflict"))
            continue
        citations: list[FileCitation] = []
        materials: dict[UUID, FileMaterial] = {}
        scope_id = scopes[block]
        for locations in selection_for_block:
            source = sources[locations.relative_path]
            source_id = source.evidence_source_id(snapshot.report_id)
            source_paths[source_id] = locations.relative_path
            version = FileSourceRevision(source_id=source_id, source_sha256=source.sha256, declaration_revision=1)
            for ordinal in locations.ordinals:
                excerpt = by_location.get(locations.relative_path, {}).get(ordinal)
                if excerpt is None or len(excerpt.text) > MAX_EVIDENCE_EXCERPT_CHARS:
                    raise EvidenceLocationError("invalid_evidence_location")
                material_id = uuid5(source_id, excerpt.locator)
                if material_id in materials:
                    raise EvidenceLocationError("duplicate_evidence_locations")
                citations.append(FileCitation(version, excerpt.locator, sha256(excerpt.text.encode()).hexdigest()))
                materials[material_id] = FileMaterial(
                    material_id=material_id, applicable_scope_ids=(scope_id,), content_markdown=excerpt.text,
                )
                raw_excerpts.setdefault(source_id, {})[excerpt.locator] = excerpt.text
        if block in selection.conflicting_blocks:
            findings.append(EvidenceFinding(block, "conflict", tuple(citations)))
            continue
        if materials:
            digest = canonical_json_sha256({
                "report": str(snapshot.report_id),
                "block": block,
                "facts": [
                    resolve_report_ref(key, snapshot.report)
                    for key in ("company_registered_name", "reporting_year", "report_period_start",
                                "report_period_end", "consolidation_scope", "consolidation_scope_note")
                ],
                "passages": [
                    (str(c.revision.source_id), c.revision.source_sha256, c.locator, c.excerpt_sha256)
                    for c in citations
                ],
            })
            status = "confirmed" if digest in snapshot.board_review.confirmed_fingerprints else "pending_confirmation"
            findings.append(EvidenceFinding(block, status, tuple(citations), digest))
            mapped[block] = BlockMappedEvidence(
                materials=tuple(materials.values()),
                decision=BlockMaterialDecision(
                    scope_id=scope_id, block_id=block, disposition="supported",
                    material_ids=tuple(materials), reason="Located source passages",
                ),
                file_routing_disposition="mapping_decision",
            )
    return ChapterEvidence(mapped, tuple(findings), source_paths, raw_excerpts)
