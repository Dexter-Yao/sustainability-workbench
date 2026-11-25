# ABOUTME: 账户 API：当前账户的权益与能力投影、首次引导已读状态。
# ABOUTME: 本机单用户模式没有注册、验证与开通端点；账号只由 ops.bootstrap_internal_accounts 建立。
# ABOUTME(en): Account API: entitlement and capability projection of the current account, plus onboarding seen state.
# ABOUTME(en): The launcher provisions the local owner, and these routes resolve its account and report entitlements.
from __future__ import annotations

from typing import Annotated

from sustainability_desk.persistence.sqlite_db import SQLiteDatabase
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from sustainability_desk.persistence.sqlite_accounts import read_account_context, has_account_permission, set_onboarding_seen
from sustainability_desk.accounts.service import (
    INTERNAL_AUDIT_REVIEWER_PERMISSION,
    AccountEntitlementError,
    AccountNotFoundError,
)
from sustainability_desk.api.auth import CurrentUser
from sustainability_desk.persistence.db import get_database

router = APIRouter(prefix="/api/account", tags=["account"])
Database = Annotated[SQLiteDatabase, Depends(get_database)]


@router.get("")
async def current_account(user: CurrentUser, database: Database) -> dict[str, object]:
    try:
        context = await read_account_context(database, user.account_id)
    except AccountNotFoundError:
        raise HTTPException(status_code=404, detail="Account 尚未建立")
    except AccountEntitlementError:
        raise HTTPException(status_code=403, detail="Account 权益状态异常")
    projection = context.api_projection()
    projection["capabilities"]["can_review_internal_audit"] = await has_account_permission(
        database,
        account_id=context.account_id,
        permission=INTERNAL_AUDIT_REVIEWER_PERMISSION,
    )
    return projection


class OnboardingSeenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # coach mark 步骤 key 由前端界面拥有；后端只约束格式与规模，不硬编码步骤集。
    steps: list[str] = Field(max_length=32)


@router.put("/onboarding-seen")
async def put_onboarding_seen(
    request: OnboardingSeenRequest, user: CurrentUser, database: Database
) -> dict[str, object]:
    """全量替换首次引导已读步骤（design.md §6.1）；空数组即「重新开启引导」。"""

    for step in request.steps:
        if not step or len(step) > 64:
            raise HTTPException(status_code=422, detail="步骤 key 必须为 1–64 字符")
    try:
        context = await read_account_context(database, user.account_id)
    except AccountNotFoundError:
        raise HTTPException(status_code=404, detail="Account 尚未建立")
    except AccountEntitlementError:
        raise HTTPException(status_code=403, detail="Account 权益状态异常")
    seen = await set_onboarding_seen(database, context.account_id, request.steps)
    return {"onboarding_seen": seen}
