# ABOUTME(en): Projects the local account and stores onboarding acknowledgements.
from __future__ import annotations

from typing import Annotated

from sustainability_desk.persistence.sqlite_db import SQLiteDatabase
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from sustainability_desk.persistence.sqlite_accounts import read_account_context, set_onboarding_seen
from sustainability_desk.accounts.service import AccountNotFoundError
from sustainability_desk.api.auth import CurrentUser
from sustainability_desk.persistence.db import get_database

router = APIRouter(prefix="/api/account", tags=["account"])
Database = Annotated[SQLiteDatabase, Depends(get_database)]


@router.get("")
async def current_account(user: CurrentUser, database: Database) -> dict[str, object]:
    try:
        context = await read_account_context(database, user.account_id)
    except AccountNotFoundError:
        raise HTTPException(status_code=404, detail="本机账户尚未建立")
    return context.api_projection()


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
        raise HTTPException(status_code=404, detail="本机账户尚未建立")
    seen = await set_onboarding_seen(database, context.account_id, request.steps)
    return {"onboarding_seen": seen}
