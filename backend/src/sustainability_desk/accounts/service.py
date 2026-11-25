# ABOUTME(en): Projects local account status and report capabilities from registered knowledge packages.
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sustainability_desk.accounts.report_execution_scope import (
    EffectiveReportScope,
    execution_scope_for_package,
)
from sustainability_desk.contract.report_profiles import (
    DEFAULT_CUSTOMER_REPORT_TYPE,
    default_report_profile_id,
    knowledge_package_for_profile,
)
from sustainability_desk.contract.topic_registry import all_report_sections


class AccountNotFoundError(Exception):
    """The authenticated local account no longer exists."""


class CapabilityDeniedError(Exception):
    """The current local account cannot carry out the requested operation."""


@dataclass(frozen=True)
class AccountContext:
    """The persisted local identity and its app access state."""

    account_id: UUID
    email: str | None
    organization_name: str | None
    status: str
    registered_at: datetime
    last_active_at: datetime
    onboarding_seen: tuple[str, ...] = ()

    @property
    def active(self) -> bool:
        """Whether this account can use report controls."""
        return self.status == "active"

    def capabilities(self) -> dict[str, object]:
        """Project account controls using the default report's knowledge package."""
        return {
            **report_capabilities(
                self, report_profile_id=default_report_profile_id(DEFAULT_CUSTOMER_REPORT_TYPE),
            ),
            "can_create_report": self.active,
            "can_edit_existing": self.active,
        }

    def api_projection(self) -> dict[str, object]:
        """Expose the account and its available controls to the standalone client."""
        return {
            "account": {
                "id": str(self.account_id),
                "email": self.email,
                "organization_name": self.organization_name,
                "status": self.status,
                "registered_at": self.registered_at.isoformat(),
                "last_active_at": self.last_active_at.isoformat(),
                "onboarding_seen": list(self.onboarding_seen),
            },
            "capabilities": self.capabilities(),
        }


def effective_report_scope(*, report_profile_id: str) -> EffectiveReportScope:
    """Derive execution bounds from the report's registered knowledge package."""
    return execution_scope_for_package(knowledge_package_for_profile(report_profile_id))


def report_capabilities(
    context: AccountContext, *, report_profile_id: str
) -> dict[str, object]:
    """Project account access and the report's applicable controls."""
    scope = effective_report_scope(report_profile_id=report_profile_id)
    return {
        "allowed_report_section_ids": [
            section.id for section in all_report_sections(scope.knowledge_package)
        ],
        "can_generate": context.active,
        "can_regenerate_sections": context.active,
        "can_export_word": context.active and scope.can_export_word,
        "material_agent_enabled": context.active and scope.material_agent_enabled,
        "collects_materiality_assessment": scope.collects_materiality_assessment,
        "allowed_quantitative_metric_keys": sorted(scope.allowed_quantitative_metric_keys()),
        "allowed_report_artifact_kinds": sorted(scope.allowed_report_artifact_kinds),
    }
