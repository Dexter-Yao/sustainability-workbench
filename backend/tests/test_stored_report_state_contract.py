# ABOUTME: StoredReportStateV4 独立领域合同测试，锁定嵌套严格解析、废弃版本拒绝与数据库边界归一化。
# ABOUTME: 状态快照中的未知结构不得被 API 或持久化层静默丢弃。
from __future__ import annotations


import pytest
from pydantic import ValidationError

from sustainability_desk.contract.stored_report_state import StoredReportStateV4
from sustainability_desk.persistence import reports


def _state() -> dict:
    return {
        "version": 4,
        "fields": {},
        "intakeItems": {},
        "generatedBlocks": {},
        "tableBlocks": {},
    }


def test_stored_report_state_rejects_unknown_nested_fields() -> None:
    with pytest.raises(ValidationError):
        StoredReportStateV4.model_validate(
            {
                **_state(),
                "generatedBlocks": {
                    "about.generated": {
                        "content": [
                            {"kind": "text", "text": "正文", "plate_internal": True}
                        ]
                    }
                },
            }
        )


def test_stored_report_state_rejects_retired_v3_with_rebuild_message() -> None:
    with pytest.raises(ValidationError, match="状态版本已废弃，请重建报告"):
        StoredReportStateV4.model_validate({**_state(), "version": 3})


def test_stored_report_state_validates_structured_input_freshness() -> None:
    state = StoredReportStateV4.model_validate(
        {
            **_state(),
            "structuredInputFreshness": {
                "assessmentContextFingerprint": "a" * 64,
                "quantitativeMetricsContextFingerprint": None,
            },
        }
    )

    assert state.structuredInputFreshness.assessmentContextFingerprint == "a" * 64
    with pytest.raises(ValidationError):
        StoredReportStateV4.model_validate(
            {
                **_state(),
                "structuredInputFreshness": {
                    "assessmentContextFingerprint": "not-sha256",
                },
            }
        )


async def test_database_read_parses_stored_report_state(database, workbench) -> None:
    from sqlite_test_support import create_report, write_sql
    from sustainability_desk.persistence.reports import InvalidStoredReportStateError

    owner = workbench[1].account_id
    report = await create_report(database, owner)
    assert (await reports.get_state(database, owner, report.id)).state["version"] == 4
    await write_sql(database, "UPDATE report_states SET state = ? WHERE report_id = ?", {"version": 3}, report.id)
    with pytest.raises(InvalidStoredReportStateError):
        await reports.get_state(database, owner, report.id)
