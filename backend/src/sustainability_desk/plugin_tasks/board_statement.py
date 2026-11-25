# ABOUTME(en): A local board statement task proof using authoritative carriers and paragraph guards.
# ABOUTME(en): The caller owns the saved report, source locations and conflict assessments.
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal
from uuid import UUID

from sustainability_desk.contract.compiled_definition import load_compiled_report_definition
from sustainability_desk.contract.disclosure_coverage import load_report_level_obligations
from sustainability_desk.contract.knowledge_packages import knowledge_package_of
from sustainability_desk.contract.models import Block, Report
from sustainability_desk.contract.report_values import resolve_report_ref
from sustainability_desk.contract.structured_inputs import canonical_json_sha256
from sustainability_desk.contract.visibility import visible_block_in_report
from sustainability_desk.llm.generate import GeneratedParagraphVariants, prepare_generation_context
from sustainability_desk.llm.generation_guardrails import GuardrailViolation, check_paragraph_variants
from sustainability_desk.llm.prompts import ModelContext, render_prompt
from sustainability_desk.material.intake.file_agent_contract import FileDossier, FileSourceRevision
from sustainability_desk.material.mapping.decisions import (
    BlockMaterialDecisionDraft,
    materials_for_scope,
    validate_mapping_decisions,
)
from sustainability_desk.material.mapping.scope import MappingScopeDefinition, assemble_mapping_tasks

_OBLIGATION_KEY = "c2.board_statement"
_STATEMENT_SCOPE_FIELDS = (
    "company_registered_name", "reporting_year", "report_period_start", "report_period_end",
    "consolidation_scope", "consolidation_scope_note",
)
type EvidenceStatus = Literal["missing", "conflict", "pending_confirmation", "confirmed", "user_statement"]


@dataclass(frozen=True)
class FileCitation:
    """An adopted excerpt bound to a frozen file revision and a caller-verified location."""

    revision: FileSourceRevision
    locator: str
    excerpt_sha256: str


@dataclass(frozen=True)
class EvidenceFinding:
    """The shared decision for one carrier of the board statement obligation."""

    block_id: str
    status: EvidenceStatus
    citations: tuple[FileCitation, ...] = ()
    basis_fingerprint: str | None = None

    @property
    def can_draft(self) -> bool:
        """Return whether this carrier has sufficient, undisputed evidence for a draft."""
        return self.status in {"pending_confirmation", "confirmed", "user_statement"}

    @property
    def blocks_formal_export(self) -> bool:
        """Return whether this decision contributes a formal export blocker."""
        return self.status not in {"confirmed", "user_statement"}


@dataclass(frozen=True)
class ParagraphProposal:
    """Guarded text with a target and evidence fingerprint supplied by the task."""

    block_id: str
    content: str
    basis_fingerprint: str


@dataclass(frozen=True)
class BoardStatementDefinition:
    """The existing package obligation and mapping scope for the board statement."""

    section_key: str
    block_ids: tuple[str, ...]
    scope: MappingScopeDefinition


def board_statement_definition(report: Report) -> BoardStatementDefinition:
    """Resolve and check the authoritative carriers and mapping scope for this report."""
    package = knowledge_package_of(report)
    obligation = next(
        (item for item in load_report_level_obligations(package) if item.obligationKey == _OBLIGATION_KEY), None
    )
    if obligation is None or not obligation.carrierBlockIds or len(obligation.carrierSectionKeys) != 1:
        raise ValueError("board_statement_obligation_unavailable")
    carrier_ids = obligation.carrierBlockIds
    if not all(visible_block_in_report(report, block_id) for block_id in carrier_ids):
        raise ValueError("board_statement_carrier_unavailable")
    assembly = assemble_mapping_tasks(
        load_compiled_report_definition(package), active_block_ids=frozenset(carrier_ids)
    )
    if len(assembly.scopes) != 1:
        raise ValueError("board_statement_mapping_scope_unavailable")
    (scope,) = assembly.scopes
    if {task.block_id for task in scope.block_tasks} != set(carrier_ids):
        raise ValueError("board_statement_mapping_scope_unavailable")
    return BoardStatementDefinition(obligation.carrierSectionKeys[0], carrier_ids, scope)


@dataclass(frozen=True)
class _BlockTask:
    block: Block
    context: ModelContext
    evidence: EvidenceFinding


@dataclass(frozen=True)
class BoardStatementTask:
    """Prepare scoped requests and assess a single saved report snapshot without writing it."""

    _report: Report
    _blocks: tuple[_BlockTask, ...]

    def _block_task(self, block_id: str) -> _BlockTask:
        for task in self._blocks:
            if task.block.id == block_id:
                return task
        raise ValueError("block_outside_chapter")

    def prompt(self, block_id: str) -> tuple[str, str]:
        """Return the approved paragraph prompt for a carrier that can be drafted."""
        task = self._block_task(block_id)
        if not task.evidence.can_draft:
            raise ValueError(task.evidence.status)
        return render_prompt(task.context, n=1)

    def validate_proposal(self, block_id: str, host_output: str | bytes) -> ParagraphProposal:
        """Parse one host paragraph and run the product's guard against the same context."""
        task = self._block_task(block_id)
        finding = task.evidence
        if not finding.can_draft or finding.basis_fingerprint is None:
            raise ValueError(finding.status)
        result = GeneratedParagraphVariants.model_validate_json(host_output)
        if len(result.variants) != 1 or result.variants[0].displayTitle is not None:
            raise ValueError("expected_one_paragraph_without_title")
        content = result.variants[0].content
        issues = check_paragraph_variants(task.block, self._report, task.context, [content])
        if issues:
            raise GuardrailViolation(issues)
        return ParagraphProposal(block_id, content, finding.basis_fingerprint)

    def require_current_proposal(self, proposal: ParagraphProposal) -> None:
        """Reject a deferred proposal if its evidence has changed in this snapshot."""
        finding = self._block_task(proposal.block_id).evidence
        if not finding.can_draft or proposal.basis_fingerprint != finding.basis_fingerprint:
            raise ValueError("proposal_evidence_changed")

    def diagnose(self, confirmed: frozenset[str] = frozenset()) -> tuple[EvidenceFinding, ...]:
        """Reconcile current carrier evidence with previously confirmed fingerprints."""
        return tuple(
            EvidenceFinding(finding.block_id, "confirmed", finding.citations, finding.basis_fingerprint)
            if finding.status == "pending_confirmation" and finding.basis_fingerprint in confirmed
            else finding
            for finding in (task.evidence for task in self._blocks)
        )

    def confirm(
        self, displayed: frozenset[str], *, confirmed: frozenset[str] = frozenset()
    ) -> frozenset[str]:
        """Confirm the presented batch against a task rebuilt from current evidence."""
        findings = self.diagnose(confirmed)
        pending = frozenset(
            finding.basis_fingerprint for finding in findings
            if finding.status == "pending_confirmation" and finding.basis_fingerprint is not None
        )
        if displayed != pending:
            raise ValueError("confirmation_evidence_changed")
        return pending | frozenset(
            finding.basis_fingerprint for finding in findings
            if finding.status == "confirmed" and finding.basis_fingerprint is not None
        )

    def export_blockers(self, confirmed: frozenset[str] = frozenset()) -> tuple[EvidenceFinding, ...]:
        """Project this chapter's export blockers from the same findings shown in diagnosis."""
        return tuple(finding for finding in self.diagnose(confirmed) if finding.blocks_formal_export)


def _basis_fingerprint(
    report_id: UUID,
    report: Report,
    block_id: str,
    context: ModelContext,
    citations: tuple[FileCitation, ...],
) -> str:
    # Bind facts and locations independently of prompt wording and mapping run identities.
    source_keys = sorted({
        (str(c.revision.source_id), c.revision.source_sha256, c.revision.declaration_revision,
         c.locator, c.excerpt_sha256)
        for c in citations
    })
    return canonical_json_sha256({
        "report": str(report_id),
        "scope": {field: resolve_report_ref(field, report) for field in _STATEMENT_SCOPE_FIELDS},
        "obligation": _OBLIGATION_KEY,
        "block": block_id,
        "answers": [(item.text, item.note) for item in context.evidence.intake_facts],
        "citations": source_keys,
    })


def prepare_board_statement(
    report: Report,
    *,
    report_id: UUID,
    dossiers: tuple[FileDossier, ...],
    mapping: tuple[BlockMaterialDecisionDraft, ...],
    locators: Mapping[UUID, str],
    sufficient_user_blocks: frozenset[str],
    conflicting_blocks: frozenset[str] = frozenset(),
) -> BoardStatementTask:
    """Prepare the package-owned mandatory statement from located files and structured answers.

    The caller supplies verified locations, sufficient user answers and identified conflicts.
    Rebuild from current sources before applying proposals or confirmations.
    """
    snapshot = report.model_copy(deep=True)
    board_definition = board_statement_definition(snapshot)
    scope = board_definition.scope
    if not (sufficient_user_blocks | conflicting_blocks).issubset(board_definition.block_ids):
        raise ValueError("evidence_assessment_outside_chapter")
    materials = {material.material_id: material for material in materials_for_scope(dossiers, scope.scope_id)}
    block_decisions = (
        validate_mapping_decisions(scope=scope, dossiers=dossiers, block_decisions=mapping).block_decisions
        if materials or mapping else ()
    )
    decisions = {decision.block_id: decision for decision in block_decisions}
    revisions = {
        material.material_id: dossier.source_revision
        for dossier in dossiers if dossier.candidate_for_mapping
        for material in dossier.materials if scope.scope_id in material.applicable_scope_ids
    }

    tasks: list[_BlockTask] = []
    for block_id in board_definition.block_ids:
        decision = decisions.get(block_id)
        selected_ids = decision.material_ids if decision and decision.disposition == "supported" else ()
        use_files = bool(selected_ids) and all(
            locators.get(material_id, "").strip() for material_id in selected_ids
        )
        selected = tuple(materials[material_id] for material_id in selected_ids) if use_files else ()
        citations = tuple(
            FileCitation(revisions[m.material_id], locators[m.material_id], sha256(m.content_markdown.encode()).hexdigest())
            for m in selected
        )
        block, context = prepare_generation_context(
            block_id, snapshot, mapped_file_materials=selected,
            block_material_decision=decision if use_files else None,
        )
        if block.type != "paragraph" or context.display_title_task is not None:
            raise ValueError("unsupported_board_statement_carrier")
        user_supported = block_id in sufficient_user_blocks and bool(context.evidence.intake_facts)
        mapping_unresolved = decision is not None and decision.disposition == "needs_attention"
        if block_id in conflicting_blocks:
            finding = EvidenceFinding(block_id, "conflict", citations)
        elif not mapping_unresolved and (citations or user_supported):
            finding = EvidenceFinding(
                block_id, "pending_confirmation" if citations else "user_statement", citations,
                _basis_fingerprint(report_id, snapshot, block_id, context, citations),
            )
        else:
            finding = EvidenceFinding(block_id, "missing")
        tasks.append(_BlockTask(block, context, finding))
    return BoardStatementTask(snapshot, tuple(tasks))
