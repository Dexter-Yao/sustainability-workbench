# ABOUTME: Account、认证身份、当前 Grant 与版本化 Profile 的唯一能力投影服务。
# ABOUTME: 缺映射、缺 Grant、过期或未知 Profile 均 fail-closed；报告服务不得自行解释权益。
# ABOUTME(en): Only capability-projection service over Account, auth identity, current Grant and versioned Profile.
# ABOUTME(en): Missing mapping or Grant, expiry and unknown Profile fail closed; report services never read grants.
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID


from sustainability_desk.accounts.entitlement_profiles import EntitlementProfile, require_profile
from sustainability_desk.accounts.report_execution_scope import execution_scope_for_profile
from sustainability_desk.contract.report_profiles import (
    DEFAULT_CUSTOMER_REPORT_TYPE,
    default_report_profile_id,
    knowledge_package_for_profile,
)
from sustainability_desk.contract.topic_registry import all_report_sections

INTERNAL_AUDIT_REVIEWER_PERMISSION = "internal_audit_reviewer"


class AccountNotFoundError(Exception):
    """认证主体尚未映射到产品 Account。"""


class AccountEntitlementError(Exception):
    """Account 没有可判定的当前权益。"""


class CapabilityDeniedError(Exception):
    """请求超出当前 Account 能力。

    消息即用户文案：API 边界直接把它作为错误响应的 message 呈现，因此只能写面向用户的
    中文句子。需要携带 account_id、profile_id 等排查上下文时，加独立属性并由边界写日志，
    不要拼进消息（见 `docs/schema-contract.md` 的错误响应契约）。
    """


@dataclass(frozen=True)
class AccountContext:
    account_id: UUID
    email: str | None
    organization_name: str | None
    status: str
    registered_at: datetime
    last_active_at: datetime
    grant_id: UUID
    profile_id: str
    starts_at: datetime
    ends_at: datetime | None
    profile: EntitlementProfile
    # 首次引导 coach mark 的已读步骤集（design.md §6.1）；只影响界面提示，不参与能力裁决。
    onboarding_seen: tuple[str, ...] = ()

    @property
    def expired(self) -> bool:
        now = datetime.now(timezone.utc)
        return self.ends_at is not None and self.ends_at <= now

    @property
    def active(self) -> bool:
        return self.can_edit_existing and not self.expired

    @property
    def can_edit_existing(self) -> bool:
        """Allow access to existing reports once an active account's grant has started."""
        return (
            self.status == "active"
            and self.starts_at <= datetime.now(timezone.utc)
        )

    def capabilities(self) -> dict[str, object]:
        active = self.active
        # Account-level capabilities have no report yet: they describe the package a new report
        # would be created on by default.
        scope = execution_scope_for_profile(
            self.profile_id,
            knowledge_package=knowledge_package_for_profile(
                default_report_profile_id(DEFAULT_CUSTOMER_REPORT_TYPE)
            ),
        )
        return {
            "allowed_report_section_ids": [
                section.id for section in all_report_sections(scope.knowledge_package)
            ],
            "section_regeneration_limit": self.profile.section_regeneration_limit,
            "can_create_report": active,
            # 活跃报告上限;列表页据此在达限时预先置灰"新建报告"并说明,
            # 而不是让用户点击后才收到 403。
            "active_report_limit": self.profile.active_report_limit,
            "can_generate": active,
            "can_regenerate_sections": active,
            "can_export_word": active and scope.can_export_word,
            "material_agent_enabled": active and scope.material_agent_enabled,
            "can_edit_existing": self.can_edit_existing,
            "collects_materiality_assessment": scope.collects_materiality_assessment,
            "allowed_quantitative_metric_keys": sorted(
                scope.allowed_quantitative_metric_keys()
            ),
            "allowed_report_artifact_kinds": sorted(
                scope.allowed_report_artifact_kinds
            ),
        }

    def api_projection(self) -> dict[str, object]:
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
            "entitlement": {
                "grant_id": str(self.grant_id),
                "profile_id": self.profile_id,
                "starts_at": self.starts_at.isoformat(),
                "ends_at": self.ends_at.isoformat() if self.ends_at else None,
                "expired": self.expired,
            },
            "capabilities": self.capabilities(),
        }


def effective_report_profile(
    context: AccountContext,
    *,
    created_under_profile_id: str,
) -> EntitlementProfile:
    """Report 的权益跟随当前 Grant；创建时 Profile 只作存档，不再影响裁决。"""

    require_profile(created_under_profile_id)
    return context.profile


def effective_report_scope(
    context: AccountContext,
    *,
    created_under_profile_id: str,
    report_profile_id: str,
):
    """返回单份 Report 的当前有效执行范围，供 HTTP 与 worker 共同重用。"""

    require_profile(created_under_profile_id)
    return execution_scope_for_profile(
        context.profile_id,
        knowledge_package=knowledge_package_for_profile(report_profile_id),
    )


def active_report_slot_limit(
    context: AccountContext, *, created_under_profile_id: str
) -> int:
    """读取当前 Account 可保留的活跃报告名额。"""

    require_profile(created_under_profile_id)
    return context.profile.active_report_limit


def report_capabilities(
    context: AccountContext,
    *,
    created_under_profile_id: str,
    report_profile_id: str,
) -> dict[str, object]:
    """投影 Account 与单份 Report 合并后的实际能力，供前后端共同显示和裁决。"""
    profile = effective_report_profile(
        context,
        created_under_profile_id=created_under_profile_id,
    )
    active = context.active
    scope = effective_report_scope(
        context,
        created_under_profile_id=created_under_profile_id,
        report_profile_id=report_profile_id,
    )
    return {
        "allowed_report_section_ids": [
            section.id for section in all_report_sections(scope.knowledge_package)
        ],
        "section_regeneration_limit": profile.section_regeneration_limit,
        "can_generate": active,
        "can_regenerate_sections": active,
        "can_export_word": active and scope.can_export_word,
        "material_agent_enabled": active and scope.material_agent_enabled,
        "collects_materiality_assessment": scope.collects_materiality_assessment,
        "allowed_quantitative_metric_keys": sorted(
            scope.allowed_quantitative_metric_keys()
        ),
        "allowed_report_artifact_kinds": sorted(
            scope.allowed_report_artifact_kinds
        ),
    }
