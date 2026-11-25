# ABOUTME(en): Validates direct materiality input for both HTTP and local report workspaces.
from __future__ import annotations

from sustainability_desk.contract.models import (
    AssessmentScoreScale, MaterialityAssessmentInput, MaterialityScoreInput,
    MaterialityThreshold, Report,
)
from sustainability_desk.contract.report_api import AssessmentScoreWrite
from sustainability_desk.contract.topic_registry import applicable_scoring_topics


class StructuredInputRequestError(ValueError):
    """A typed failure when a user submits structured report inputs."""

    def __init__(self, code: str, message: str) -> None:
        """Keep the machine code separate from the display message."""
        self.code = code
        self.message = message
        super().__init__(message)


def score_scale(report: Report) -> AssessmentScoreScale:
    if report.assessmentScoreScale is None:
        raise StructuredInputRequestError(
            "assessment_score_scale_missing",
            "当前报告合同未声明重要性评分尺度。",
        )
    return report.assessmentScoreScale


def reporting_year(report: Report) -> int:
    field = report.fields.get("reporting_year")
    value = field.value if field is not None else None
    try:
        year = int(value)
    except (TypeError, ValueError):
        raise StructuredInputRequestError(
            "reporting_year_missing",
            "请先填写报告年份，再提交重要性评分。",
        ) from None
    if not 1900 <= year <= 9999:
        raise StructuredInputRequestError(
            "reporting_year_invalid",
            "报告年份不符合当前报告合同。",
        )
    return year


def validated_assessment(
    report: Report,
    *,
    threshold: MaterialityThreshold,
    scores: list[AssessmentScoreWrite],
    require_complete: bool = True,
) -> MaterialityAssessmentInput:
    """校验并排序评分输入；require_complete=False 时允许子集草稿，但仍拒绝重复与非适用议题。"""

    topics = applicable_scoring_topics(report)
    required_ids = [topic.id for topic in topics]
    required_id_set = set(required_ids)
    supplied_ids = [score.assessmentTopicId for score in scores]
    if len(set(supplied_ids)) != len(supplied_ids):
        raise StructuredInputRequestError(
            "assessment_topic_duplicate",
            "重要性评分包含重复议题。",
        )
    unexpected = [
        topic_id for topic_id in supplied_ids if topic_id not in required_id_set
    ]
    if require_complete:
        missing = [
            topic_id for topic_id in required_ids if topic_id not in supplied_ids
        ]
        if missing or unexpected:
            raise StructuredInputRequestError(
                "assessment_scope_mismatch",
                (
                    f"重要性评分必须完整覆盖当前 {len(required_ids)} 个适用议题；"
                    f"缺少 {len(missing)} 项，多出 {len(unexpected)} 项。"
                ),
            )
    elif unexpected:
        raise StructuredInputRequestError(
            "assessment_scope_mismatch",
            f"重要性评分包含 {len(unexpected)} 项当前不适用的议题。",
        )
    scale = score_scale(report)
    from sustainability_desk.contract.materiality_scoring import (
        validate_materiality_score,
    )

    try:
        validate_materiality_score(threshold.financial, scale)
        validate_materiality_score(threshold.impact, scale)
    except ValueError as error:
        raise StructuredInputRequestError(
            "assessment_score_invalid",
            str(error),
        ) from error
    by_id = {score.assessmentTopicId: score for score in scores}
    ordered: list[MaterialityScoreInput] = []
    for topic_id in required_ids:
        score = by_id.get(topic_id)
        if score is None:
            continue
        try:
            ordered.append(
                MaterialityScoreInput(
                    assessmentTopicId=topic_id,
                    financialScore=validate_materiality_score(
                        score.financialScore,
                        scale,
                    ),
                    impactScore=validate_materiality_score(
                        score.impactScore,
                        scale,
                    ),
                )
            )
        except ValueError as error:
            raise StructuredInputRequestError(
                "assessment_score_invalid",
                f"议题 {topic_id}：{error}",
            ) from error
    return MaterialityAssessmentInput(
        reportingYear=reporting_year(report),
        threshold=threshold,
        scores=ordered,
    )
