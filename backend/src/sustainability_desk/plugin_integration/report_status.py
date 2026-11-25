# ABOUTME(en): Projects the latest saved report, chapter work and delivery into a single host-readable receipt.
from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from sustainability_desk.contract.language import Language
from sustainability_desk.contract.models import ExplicitGenerationEvidenceSelector
from sustainability_desk.contract.prior_disclosure import pillar_rank_in_report
from sustainability_desk.contract.report_values import resolve_report_ref
from sustainability_desk.llm.generation_plan import BlockMappedEvidence
from sustainability_desk.plugin_integration.chapter_tasks import Chapter, block_ref, can_omit, report_chapters
from sustainability_desk.plugin_integration.references import reference
from sustainability_desk.plugin_integration.report_inputs import preparation_blockers
from sustainability_desk.plugin_integration.report_session import ReportSessionView

type Stage = Literal["not_started", "collecting", "drafting", "review", "ready_to_export", "delivered"]
type DraftState = Literal["pending", "partial", "saved", "edited", "needs_review"]
type DeliveryState = Literal["blocked", "ready", "current"]


class StatusModel(BaseModel):
    """Typed result of the host's read-only report status tool."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ReportIdentity(StatusModel):
    """Describe the active standard and report language without dumping stored inputs."""

    framework: Literal["HKEX"] = "HKEX"
    language: Language = "zh-Hant"
    reportingYear: int | None = None


class ChapterStatus(StatusModel):
    """A visible chapter's current writing progress."""

    ref: str
    label: str
    state: DraftState
    remaining: int = Field(ge=0)


class EvidenceStatus(StatusModel):
    """Count only live evidence decisions from the current report."""

    needsAnswer: int = Field(default=0, ge=0)
    needsConfirmation: int = Field(default=0, ge=0)
    hasConflict: int = Field(default=0, ge=0)


class NextAction(StatusModel):
    """A task-linked suggestion that never changes the report."""

    kind: Literal["start_report", "answer_input", "check_inputs", "review_sources", "draft_chapter",
                  "dispose_omissions", "confirm_evidence", "review_export", "export_word"]
    label: str | None = None
    ref: str | None = None


class ReportStatus(StatusModel):
    """Compact host projection. The workspace snapshot remains authoritative."""

    contract: Literal["sustainability_desk.report_status.v1"] = "sustainability_desk.report_status.v1"
    revision: UUID | None = None
    stage: Stage
    report: ReportIdentity | None = None
    chapters: tuple[ChapterStatus, ...] = ()
    evidence: EvidenceStatus = EvidenceStatus()
    delivery: DeliveryState = "blocked"
    nextActions: tuple[NextAction, ...] = ()


def chapter_tasks(view: ReportSessionView, chapter: Chapter) -> list[dict]:
    """Expose pending work and data-dependent omissions as separate host actions."""
    findings = {item.block_id: item for item in view.findings}
    tasks = []
    ordered = sorted(chapter.blocks, key=lambda block: (
        not (block.generation and block.generation.producesConclusion),
        pillar_rank_in_report(view.workspace.report, block.id),
    ))
    for block in ordered:
        finding = findings.get(block.id)
        if finding and not finding.can_draft:
            state = "blocked"
        elif block.id in view.stale_blocks:
            state = "needs_review"
        elif block.state == "ready":
            state = "edited" if block.id in view.workspace.edited_block_ids else "saved"
        elif can_omit(block, view.workspace.report, view.chapter_evidence.get(block.id, BlockMappedEvidence())):
            state = "omitted" if block.state == "omitted" else "omittable"
        else:
            state = "pending"
        selector = block.generation.inputs.evidence if block.generation else None
        tasks.append({
            "ref": block_ref(block.id), "kind": "table" if block.type == "table" else "paragraph",
            "state": state, "definesAssessmentConclusion": bool(block.generation and block.generation.producesConclusion),
            "evidence": finding.status if finding else None,
            "answerRefs": [reference("input", key) for key in selector.intakeItems]
            if isinstance(selector, ExplicitGenerationEvidenceSelector) else [],
        })
    return tasks


def _chapter_status(chapter: Chapter, statuses: list[str]) -> ChapterStatus:
    done = sum(state in {"saved", "edited", "omitted"} for state in statuses)
    pending = len(statuses) - done
    if "needs_review" in statuses:
        state = "needs_review"
    elif not pending:
        state = "edited" if "edited" in statuses else "saved"
    else:
        state = "partial" if done else "pending"
    return ChapterStatus(ref=chapter.ref, label=chapter.title, state=state, remaining=pending)


def project_status(view: ReportSessionView | None, *, delivered: bool = False) -> ReportStatus:
    """Resolve the product stage, evidence, chapter progress and next actions once."""
    if view is None:
        return ReportStatus(stage="not_started", nextActions=(NextAction(kind="start_report"),))
    snapshot = view.workspace
    chapters = report_chapters(snapshot.report)
    writing_states = {chapter.ref: [task["state"] for task in chapter_tasks(view, chapter)] for chapter in chapters}
    chapter_statuses = tuple(_chapter_status(chapter, writing_states[chapter.ref]) for chapter in chapters)
    blockers = preparation_blockers(snapshot)
    evidence = EvidenceStatus(
        needsAnswer=sum(item.status == "missing" for item in view.findings),
        needsConfirmation=sum(item.status == "pending_confirmation" for item in view.findings),
        hasConflict=sum(item.status == "conflict" for item in view.findings),
    )
    source_changed = any(item.code in {"selected_source_changed", "invalid_evidence_location"}
                         for item in view.diagnostics.issues)
    ordered = sorted(
        chapters,
        key=lambda ch: not any(block.generation and block.generation.producesConclusion for block in ch.blocks),
    )
    todo = {status.ref: status for status in chapter_statuses if status.remaining}
    draft_ready = [
        ch for ch in ordered if ch.ref in todo
        and any(state in {"pending", "needs_review"} for state in writing_states[ch.ref])
    ]
    omit = any("omittable" in states for states in writing_states.values())
    if delivered and view.export_ready:
        stage, delivery, actions = "delivered", "current", ()
    else:
        delivery = "ready" if view.export_ready else "blocked"
        if blockers or source_changed or evidence.hasConflict:
            stage = "collecting"
            actions = tuple(
                NextAction(kind="check_inputs", label=item.label) if item.target_handle == "field.report_period_range"
                else NextAction(kind="answer_input", label=item.label, ref=reference("input", item.target_handle))
                for item in blockers[:6]
            )
            if source_changed or evidence.hasConflict:
                actions = (*actions, NextAction(kind="review_sources"))
        elif draft_ready or omit:
            stage = "drafting"
            actions = tuple(NextAction(kind="draft_chapter", ref=ch.ref, label=ch.title) for ch in draft_ready[:4])
            if omit:
                actions = (NextAction(kind="dispose_omissions"), *actions)
            if evidence.needsAnswer:
                actions = (*actions, NextAction(kind="check_inputs"))
        elif evidence.needsAnswer:
            stage, actions = "collecting", (NextAction(kind="check_inputs"),)
        elif evidence.needsConfirmation:
            stage, actions = "review", (NextAction(kind="confirm_evidence"),)
        elif view.export_ready:
            stage, actions = "ready_to_export", (NextAction(kind="export_word"),)
        else:
            stage, actions = "review", (NextAction(kind="review_export"),)
    year = resolve_report_ref("reporting_year", snapshot.report)
    return ReportStatus(
        revision=snapshot.revision, stage=stage,
        report=ReportIdentity(reportingYear=int(year) if year is not None else None),
        chapters=chapter_statuses, evidence=evidence, delivery=delivery, nextActions=actions,
    )
