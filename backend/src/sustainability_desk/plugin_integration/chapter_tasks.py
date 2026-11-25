# ABOUTME(en): Prepares deterministic chapter jobs and validates Codex output with the product's guards.
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from sustainability_desk.contract.models import Block, Report, RowOrigin
from sustainability_desk.contract.report_values import resolve_report_ref
from sustainability_desk.contract.structured_inputs import canonical_json_sha256
from sustainability_desk.contract.table_ops import build_expanded_rows, data_row
from sustainability_desk.contract.visibility import visible
from sustainability_desk.llm.generate import GeneratedParagraphVariants, prepare_generation_context
from sustainability_desk.llm.generation_guardrails import (
    GuardrailIssue, GuardrailViolation, check_display_title_variants, check_paragraph_variants, check_table_cells,
)
from sustainability_desk.llm.generation_plan import (
    BlockMappedEvidence, _material_gate_verdict, _title_section_key, blocks_for_section,
)
from sustainability_desk.llm.prompts import ModelContext, render_complete_prompt, render_prompt
from sustainability_desk.llm.table_schema import RowSeed, expanded_row_model, row_model_from_columns
from sustainability_desk.llm.table_task import (
    _apply_fixed_seed_cells, _assessment_iro_row_seeds, _build_table_model_context,
    _normalize_generated_table_cells, _resolve_block,
)
from sustainability_desk.plugin_integration.references import reference
from sustainability_desk.plugin_tasks.board_statement import EvidenceFinding


@dataclass(frozen=True)
class Chapter:
    """One visible report chapter and its package-owned generatable blocks."""

    key: str
    title: str
    blocks: tuple[Block, ...]

    @property
    def ref(self) -> str:
        """Give the host an address without passing the report's internal key."""
        return reference("chapter", self.key)


def report_chapters(report: Report) -> tuple[Chapter, ...]:
    """Use the same visibility and task ownership as standalone generation."""
    return tuple(
        Chapter(section.key, section.title, tuple(blocks_for_section(report, section.key)))
        for section in report.sections if visible(section, report)
    )


def block_ref(block_id: str) -> str:
    """Identify a task without formatting its contract identifier as user content."""
    return reference("draft", block_id)


def can_omit(block: Block, report: Report, evidence: BlockMappedEvidence) -> bool:
    """Only deterministic product rules may leave a scheduled output out of the report."""
    if _material_gate_verdict(block, report, evidence) is not None:
        return True
    seeds = _assessment_iro_row_seeds(block, report) if block.type == "table" else None
    return seeds == []


@dataclass(frozen=True)
class ParagraphTask:
    """One host writing request frozen to its revision by the caller."""

    block: Block
    context: ModelContext
    report: Report

    def prompt(self) -> tuple[str, str]:
        """Return the package's normal prose brief and scoped input facts."""
        return render_prompt(self.context, n=1)

    def accept(self, payload: object) -> dict[str, Any]:
        """Parse and check the host's single proposal before forming a V4 result."""
        variants = GeneratedParagraphVariants.model_validate(payload).variants
        if len(variants) != 1:
            raise ValueError("expected_one_paragraph")
        (variant,) = variants
        title_key = _title_section_key(self.report, self.block.id)
        if (variant.displayTitle is None) != (title_key is None):
            raise ValueError("invalid_paired_title")
        issues = check_paragraph_variants(self.block, self.report, self.context, [variant.content])
        if variant.displayTitle is not None:
            issues.extend(check_display_title_variants(
                self.block, self.report, self.context, [variant.displayTitle],
            ))
        if issues:
            raise GuardrailViolation(issues)
        return {"blockId": self.block.id, "kind": "paragraph", "status": "ready",
                "variants": [variant.model_dump()], "titleSectionKey": title_key}


def paragraph_task(block_id: str, report: Report, evidence: BlockMappedEvidence) -> ParagraphTask:
    """Prepare the existing paragraph contract using only adopted source passages."""
    block, context = prepare_generation_context(
        block_id, report, mapped_file_materials=evidence.materials, block_material_decision=evidence.decision,
    )
    if block.type != "paragraph":
        raise ValueError("not_a_paragraph")
    return ParagraphTask(block, context, report)


@dataclass(frozen=True)
class TableRowTask:
    """One existing assessment topic anchored by the report, with model-owned disclosures."""

    ref: str
    seed: RowSeed
    context: ModelContext
    schema: type[BaseModel]
    system: str
    user: str


class TableRowRejected(GuardrailViolation):
    """Link a deterministic guard result to the row the host can revise."""

    def __init__(self, row_ref: str, issues: list[GuardrailIssue]) -> None:
        """Preserve the validator's checks and the public task reference."""
        super().__init__(issues)
        self.row_ref = row_ref


def table_tasks(block: Block, report: Report, evidence: BlockMappedEvidence) -> tuple[TableRowTask, ...]:
    """Prepare the package's assessment-anchored rows for Codex, with no extra model runtime."""
    template_block, template = _resolve_block(block.id, report)
    seeds = _assessment_iro_row_seeds(template_block, report)
    if seeds is None or template_block.table is None or template_block.generation is None:
        raise ValueError("unsupported_table_task")
    expansion = template_block.generation.rowExpansion
    columns = template_block.table.colDefs
    schema = expanded_row_model(columns, expansion) if expansion else row_model_from_columns(columns)
    tasks = []
    for index, seed in enumerate(seeds):
        context = _build_table_model_context(
            template_block, template, report, row_seed=seed, mapped_file_materials=evidence.materials,
            block_material_decision=evidence.decision,
        )
        system, user = render_complete_prompt(context, columns, expansion=expansion)
        tasks.append(TableRowTask(reference("row", f"{block.id}:{index}"), seed, context, schema, system, user))
    return tuple(tasks)


def accept_table(
    block: Block, report: Report, tasks: tuple[TableRowTask, ...], payloads: dict[str, dict],
) -> dict[str, Any]:
    """Accept the complete anchored table atomically through the standalone row schema and guards."""
    if not tasks or set(payloads) != {task.ref for task in tasks} or block.table is None or block.generation is None:
        raise ValueError("incomplete_table")
    rows = []
    for task in tasks:
        payload = task.schema.model_validate(payloads[task.ref]).model_dump()
        cells = _normalize_generated_table_cells(block, _apply_fixed_seed_cells(block, task.seed, payload))
        issues = check_table_cells(block, report, task.context, cells)
        if issues:
            raise TableRowRejected(task.ref, issues)
        origin = RowOrigin(theme=task.seed.theme, category=task.seed.category, driver_hint=task.seed.driver_hint)
        expansion = block.generation.rowExpansion
        if expansion:
            rows.extend(build_expanded_rows(block.table.colDefs, expansion, [cells], state="ready", origin=origin))
        else:
            rows.append(data_row(block.table.colDefs, cells, state="ready", origin=origin))
    return {"blockId": block.id, "kind": "table", "status": "ready", "rows": [
        row.model_dump(by_alias=True) for row in rows
    ]}


def draft_basis(
    block: Block, report: Report, mapped: BlockMappedEvidence, finding: EvidenceFinding | None,
) -> str:
    """Fingerprint current business inputs, leaving prompts, host state and package versions out."""
    context = paragraph_task(block.id, report, mapped).context if block.type == "paragraph" else None
    return canonical_json_sha256({
        "entity": [resolve_report_ref(key, report) for key in
                   ("company_registered_name", "reporting_year", "report_period_start",
                    "report_period_end", "consolidation_scope", "consolidation_scope_note")],
        "evidence": finding.basis_fingerprint if finding else None,
        "writingFacts": context.evidence.model_dump(mode="json") if context is not None else None,
        "priorDisclosures": [item.model_dump(mode="json") for item in context.prior_disclosures] if context else [],
        "assessment": [item.model_dump(mode="json") for item in context.assessment] if context else [],
        "topics": [seed.model_dump(mode="json") for seed in (_assessment_iro_row_seeds(block, report) or ())],
    })
