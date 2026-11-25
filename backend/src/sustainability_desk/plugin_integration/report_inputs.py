# ABOUTME(en): Project and validate user-entered inputs for the local report workspace.
# ABOUTME(en): The input adapter, knowledge package and structured fingerprints own the business rules.
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from sustainability_desk.contract.assessment_classify import DEFAULT_THRESHOLD
from sustainability_desk.contract.assessment_inputs import validated_assessment
from sustainability_desk.contract.compiled_definition import COMPILED_SEMANTICS_VERSION
from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.contract.knowledge_packages import knowledge_package_of
from sustainability_desk.contract.loader import load_package_contract, quantitative_metrics_vocabulary
from sustainability_desk.contract.models import QuantitativeMetricDraft, QuantitativeMetricsMeta
from sustainability_desk.contract.report_api import AssessmentScoreWrite
from sustainability_desk.contract.report_preparation import PreparationBlocker, generation_preparation_blockers
from sustainability_desk.contract.report_profiles import load_report_profile_registry
from sustainability_desk.contract.report_revision import build_report_revision
from sustainability_desk.contract.stakeholder_engagement import reconcile_stakeholder_engagement_profile
from sustainability_desk.contract.stored_report_state import StoredReportMetaV4, StoredReportStateV4
from sustainability_desk.contract.structured_inputs import (
    StructuredInputContext, assessment_context_fingerprint, quantitative_metrics_context_fingerprint,
)
from sustainability_desk.contract.topic_registry import applicable_scoring_topics
from sustainability_desk.material.input_adapter import InputWrite, LightweightReportInputAdapter, MaterialInputTarget
from sustainability_desk.plugin_integration.references import reference
from sustainability_desk.plugin_workspace.workspace import WorkspaceReport
from sustainability_desk.quantitative_metrics import (
    all_quantitative_metrics, greenhouse_gas_accounting_standard_options, validate_complete_quantitative_metrics,
)

type InputArea = Literal["report", "questions", "assessment", "metrics"]


class InputChange(BaseModel):
    """A proposed answer addressed by the public input catalog."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    ref: str
    answer: str | int | float | list[str]
    supplement: str | None = None


class AssessmentChange(BaseModel):
    """One user-supplied score for a currently applicable topic."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    ref: str
    financial: float
    impact: float


class MetricsChange(BaseModel):
    """The user's quantitative entries and their declared accounting method."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    values: dict[str, QuantitativeMetricDraft]
    greenhouseGasAccountingStandard: str | None = None
    greenhouseGasAccountingStandardOther: str | None = None


class ReportInputPatch(BaseModel):
    """A user-reviewed set of report facts to apply to a single revision."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    answers: tuple[InputChange, ...] = Field(default=(), max_length=300)
    assessment: tuple[AssessmentChange, ...] | None = None
    metrics: MetricsChange | None = None


def structured_context(snapshot: WorkspaceReport) -> StructuredInputContext:
    """Bind direct entry to the same company and period fingerprint as standalone."""
    return StructuredInputContext(
        reportId=snapshot.report_id,
        contractVersion=contract_version(knowledge_package_of(snapshot.report)),
        compiledSemanticsVersion=COMPILED_SEMANTICS_VERSION,
    )


def preparation_blockers(snapshot: WorkspaceReport) -> tuple[PreparationBlocker, ...]:
    """Read required facts from the package-owned initial-generation checks."""
    package_id = snapshot.report.knowledgePackageId
    profile = next(
        profile for profile in load_report_profile_registry().profiles.values()
        if profile.knowledge_package == package_id
    )
    return generation_preparation_blockers(state=snapshot.state, profile=profile, report=snapshot.report)


def _answers(snapshot: WorkspaceReport) -> dict[str, MaterialInputTarget]:
    package = knowledge_package_of(snapshot.report)
    return {
        reference("input", target.key): target
        for target in LightweightReportInputAdapter(package).targets()
        if target.target_type != "quantitative_metric"
    }


def _answer_label(snapshot: WorkspaceReport, target: MaterialInputTarget) -> str:
    if target.target_type == "field":
        return snapshot.report.fields[target.key.removeprefix("field.")].label
    return target.prompt


def input_catalog(snapshot: WorkspaceReport, area: InputArea) -> dict[str, object]:
    """Show one collection area and its currently applicable targets."""
    package = knowledge_package_of(snapshot.report)
    if area == "assessment":
        assessment = snapshot.state.assessmentInput
        scored = {score.assessmentTopicId for score in assessment.scores} if assessment else set()
        return {"items": [
            {"ref": reference("topic", topic.id), "label": topic.name, "answered": topic.id in scored}
            for topic in applicable_scoring_topics(snapshot.report)
        ]}
    if area == "metrics":
        metrics = snapshot.state.meta.quantitativeMetrics.metrics if snapshot.state.meta else {}
        return {
            "items": [
                {"ref": reference("metric", metric.key), "label": metric.metricLabel, "unit": metric.unit,
                 "answered": metric.key in metrics}
                for metric in all_quantitative_metrics(package)
            ],
            "accountingStandards": greenhouse_gas_accounting_standard_options(package),
        }
    keys = {item.key for item in load_package_contract(package).intakeItems}
    adapter = LightweightReportInputAdapter(package)
    return {"items": [
        {
            "ref": ref,
            "label": _answer_label(snapshot, target),
            "kind": target.kind,
            "options": target.options,
            "minChars": target.min_chars,
            "maxChars": target.max_chars,
            "required": target.collection_priority == "core",
            "answered": adapter.current_value(snapshot.state, target.key)[0] not in (None, "", []),
        }
        for ref, target in _answers(snapshot).items()
        if (target.target_type == "intake" and target.key not in keys)
        == (area == "questions")
    ]}


def input_preview(snapshot: WorkspaceReport, patch: ReportInputPatch) -> list[dict]:
    """Describe the exact proposed writes to the human reviewing them."""
    labels = {ref: _answer_label(snapshot, target) for ref, target in _answers(snapshot).items()}
    rows = [{"label": labels[item.ref], "answer": item.answer, "note": item.supplement}
            for item in patch.answers]
    if patch.assessment is not None:
        topics = {item["ref"]: item["label"] for item in input_catalog(snapshot, "assessment")["items"]}
        rows.extend({"label": topics[item.ref], "scores": [item.financial, item.impact]}
                    for item in patch.assessment)
    if patch.metrics is not None:
        metrics = {item["ref"]: item for item in input_catalog(snapshot, "metrics")["items"]}
        reasons = quantitative_metrics_vocabulary(knowledge_package_of(snapshot.report)).noValueReasonLabels
        rows.extend({"label": metrics[ref]["label"], "answer": draft.value, "unit": metrics[ref]["unit"],
                     "reason": reasons.get(draft.noValueReason), "note": draft.note, "department": draft.department}
                    for ref, draft in patch.metrics.values.items())
        if patch.metrics.greenhouseGasAccountingStandard:
            rows.append({"accountingStandard": patch.metrics.greenhouseGasAccountingStandard,
                         "note": patch.metrics.greenhouseGasAccountingStandardOther})
    return rows


def apply_report_inputs(snapshot: WorkspaceReport, patch: ReportInputPatch) -> StoredReportStateV4:
    """Parse explicit answers without converting excerpts into user statements."""
    package = knowledge_package_of(snapshot.report)
    adapter = LightweightReportInputAdapter(package)
    targets = _answers(snapshot)
    state = snapshot.state
    writes: list[InputWrite] = []
    if len({answer.ref for answer in patch.answers}) != len(patch.answers):
        raise ValueError("duplicate_input_answers")
    for change in patch.answers:
        target = targets[change.ref]
        if target.target_type == "field":
            field = snapshot.report.fields[target.key.removeprefix("field.")]
            type(field).model_validate(field.model_dump() | {"value": change.answer})
        writes.append(InputWrite(
            target_key=target.key, answer=change.answer, supplement=change.supplement,
            expected_definition_fingerprint=adapter.target_fingerprint(target.key),
            expected_target_fingerprint=adapter.fingerprint(*adapter.current_value(state, target.key)),
        ))
    if writes:
        state = StoredReportStateV4.model_validate(
            adapter.apply_automatic(state.model_dump(mode="json", by_alias=True), writes)
        )
    report = build_report_revision(state, package=package, tolerate_incomplete_assessment=True)
    context = structured_context(snapshot)
    freshness = state.structuredInputFreshness
    meta = state.meta or StoredReportMetaV4()
    assessment = state.assessmentInput
    if patch.assessment is not None:
        topics = {reference("topic", topic.id): topic.id for topic in applicable_scoring_topics(report)}
        # Confirming a supplied assessment uses the package's established default thresholds.
        assessment = validated_assessment(report, threshold=DEFAULT_THRESHOLD, scores=[
            AssessmentScoreWrite(
                assessmentTopicId=topics[score.ref], financialScore=score.financial, impactScore=score.impact,
            )
            for score in patch.assessment
        ])
        freshness = freshness.model_copy(update={"assessmentContextFingerprint": assessment_context_fingerprint(report, context)})
        meta = meta.model_copy(update={"materialityStrategy": None})
    if patch.metrics is not None:
        metric_keys = {reference("metric", metric.key): metric.key for metric in all_quantitative_metrics(package)}
        supplied = {metric_keys[ref]: draft for ref, draft in patch.metrics.values.items()}
        prior = meta.quantitativeMetrics
        metrics_context = quantitative_metrics_context_fingerprint(report, context)
        if (
            prior.metrics and freshness.quantitativeMetricsContextFingerprint != metrics_context
            and not set(prior.metrics).issubset(supplied)
        ):
            raise ValueError("quantitative_context_changed")
        method = patch.metrics.greenhouseGasAccountingStandard
        values = QuantitativeMetricsMeta(
            metrics={**prior.metrics, **supplied},
            greenhouseGasAccountingStandard=method if method is not None else prior.greenhouseGasAccountingStandard,
            greenhouseGasAccountingStandardOther=(
                patch.metrics.greenhouseGasAccountingStandardOther
                if method is not None else prior.greenhouseGasAccountingStandardOther
            ),
        )
        if validate_complete_quantitative_metrics(values, package=package):
            raise ValueError("invalid_quantitative_inputs")
        freshness = freshness.model_copy(update={
            "quantitativeMetricsContextFingerprint": metrics_context,
        })
        meta = meta.model_copy(update={"quantitativeMetrics": values})
    state = state.model_copy(update={
        "assessmentInput": assessment, "meta": meta, "structuredInputFreshness": freshness,
    })
    projected = build_report_revision(state, package=package, tolerate_incomplete_assessment=True)
    return state.model_copy(update={
        "stakeholderEngagement": reconcile_stakeholder_engagement_profile(projected),
    })
