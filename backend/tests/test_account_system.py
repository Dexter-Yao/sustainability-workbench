# ABOUTME(en): Verifies account status and report controls without a commercial profile.
from datetime import datetime, timezone
from uuid import uuid4

from knowledge_package_fixtures import SSE_PACKAGE, SSE_REPORT_PROFILE_ID
from sustainability_desk.accounts.service import AccountContext, report_capabilities
from sustainability_desk.api.reports_router import CreateReportRequest
from sustainability_desk.contract.topic_registry import all_report_sections
from sustainability_desk.quantitative_metrics import all_quantitative_metrics


def _context(status: str = "active") -> AccountContext:
    now = datetime.now(timezone.utc)
    return AccountContext(
        account_id=uuid4(),
        email=None,
        organization_name=None,
        status=status,
        registered_at=now,
        last_active_at=now,
    )


def test_suspension_disables_account_actions() -> None:
    account = _context(status="suspended")
    capabilities = account.capabilities()
    assert not any(capabilities[key] for key in (
        "can_edit_existing", "can_create_report", "can_generate",
        "can_regenerate_sections", "can_export_word", "material_agent_enabled",
    ))


def test_report_capabilities_project_the_knowledge_package() -> None:
    account = _context()
    capabilities = report_capabilities(account, report_profile_id=SSE_REPORT_PROFILE_ID)
    assert capabilities["allowed_report_section_ids"] == [
        section.id for section in all_report_sections(SSE_PACKAGE)
    ]
    assert capabilities["allowed_quantitative_metric_keys"] == sorted(
        metric.key for metric in all_quantitative_metrics(SSE_PACKAGE)
    )
    assert capabilities["allowed_report_artifact_kinds"] == ["review", "word"]
    assert capabilities["can_generate"]
    assert capabilities["can_export_word"]
    assert account.capabilities()["can_create_report"]


def test_data_classification_describes_report_inputs() -> None:
    assert CreateReportRequest().data_classification == "customer"
    assert CreateReportRequest(data_classification="synthetic").data_classification == "synthetic"
    assert CreateReportRequest(data_classification="customer").data_classification == "customer"
