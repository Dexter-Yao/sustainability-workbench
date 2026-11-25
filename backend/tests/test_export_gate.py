# ABOUTME: API 层导出闸与诊断端点单测——有阻断 issue 时 /api/export fail-loud(422)；诊断端点与导出闸同一组合根。
# ABOUTME: 直接调端点函数（不经 HTTP/TestClient），避免 httpx 依赖；阻断路径在 render 前 raise，不触发 docx 渲染。
from sqlite_test_support import create_report
import pytest
from fastapi import HTTPException
from types import SimpleNamespace

from sustainability_desk.api.app import diagnose_report, export_report
from sustainability_desk.api.auth import AuthenticatedUser
from sustainability_desk.contract.models import Field, Report
from knowledge_package_fixtures import SSE_PACKAGE


def _blocking_report() -> Report:
    return Report(knowledgePackageId=SSE_PACKAGE.id, 
        title="t",
        fields={
            "company_registered_name": Field(
                key="company_registered_name",
                label="公司注册名",
                type="string",
                source="user_input",
                required=True,
                value="",
            )
        },
        sections=[],
    )


async def test_export_rejects_blocking_report(database, workbench):
    """owner 报告有阻断级 issue 时导出 fail-loud：422 + 结构化 issues（D2）。"""
    owner = workbench[1].account_id
    report_id = (await create_report(database, owner)).id
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(database=database))
    )
    with pytest.raises(HTTPException) as exc:
        await export_report(
            _blocking_report(),
            request=request,
            user=AuthenticatedUser(account_id=owner),
            report_id=report_id,
        )
    assert exc.value.status_code == 422
    assert exc.value.detail["issues"]
    assert exc.value.detail["blocking"] is True


async def test_diagnose_endpoint_matches_export_gate_composition(database, workbench):
    """诊断端点与导出闸同一组合根：同一报告，抽屉看到的阻断集与导出闸拦截的一致。"""
    owner = workbench[1].account_id
    report_id = (await create_report(database, owner)).id
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(database=database))
    )
    result = await diagnose_report(
        _blocking_report(),
        request=request,
        user=AuthenticatedUser(account_id=owner),
        report_id=report_id,
    )
    assert result.blocking
    assert any(
        i.fieldKey == "company_registered_name" for i in result.issues
    )
    # readiness 同样注入（stored_state / structured_input_context 已随组合根加载）。
    assert result.readiness is not None
