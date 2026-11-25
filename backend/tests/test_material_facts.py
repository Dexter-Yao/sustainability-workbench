# ABOUTME: Exercises report-scoped storage and confirmation of material fact claims.
# ABOUTME: Model-authored drafts enter as candidates pending confirmation.
from uuid import uuid4

from sustainability_desk.material.intake.models import (
    EvidenceRef,
    MaterialFactClaim,
    MaterialFactClaimDraft,
    WorkspaceState,
    XlsxRangeLocator,
)


def _evidence(source_id=None) -> EvidenceRef:
    return EvidenceRef(
        source_id=source_id or uuid4(),
        source_label="企业信息.xlsx",
        fragment_id="sheet:基础信息:A1:B1",
        locator=XlsxRangeLocator(sheet_name="基础信息", cell_range="A1:B1"),
    )


def _confirmed_fact() -> MaterialFactClaim:
    return MaterialFactClaim.from_draft(
        MaterialFactClaimDraft(
            semantic_key="company_profile",
            value="某科技企业，主营节能设备研发与制造。",
            rationale="资料表格以精确标签给出值。",
            evidence_refs=[_evidence()],
        ),
        status="confirmed",
        confirmation_method="deterministic",
    )


def test_model_fact_draft_never_defaults_to_confirmed() -> None:
    draft = MaterialFactClaimDraft(
        semantic_key="company_profile",
        value="某科技企业",
        rationale="资料明确说明公司业务",
        evidence_refs=[_evidence()],
    )

    claim = MaterialFactClaim.from_draft(draft)

    assert claim.status == "candidate"
    assert claim.confirmation_method is None


def test_workspace_state_keeps_fact_claims_as_report_scoped_state() -> None:
    claim = _confirmed_fact()

    state = WorkspaceState(facts=[claim])
    restored = WorkspaceState.model_validate(state.model_dump(mode="json"))

    assert restored.facts == [claim]
