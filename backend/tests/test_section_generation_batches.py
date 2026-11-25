# ABOUTME(en): Covers SQLite section generation leases, replay and atomic report writes.
from __future__ import annotations

from sustainability_desk.contract.stored_report_state import StoredReportStateV4

from sqlite_test_support import read_value, write_sql

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.persistence import reports as reports_dal
from sustainability_desk.persistence.section_generations import (
    GenerationAlreadyRunningError,
    GenerationBatchStatusConflictError,
    GenerationIdempotencyConflictError,
    GenerationStateConflictError,
    complete_batch,
    fail_batch,
    latest_successful_input_fingerprint,
    reserve_batch,
)
from knowledge_package_fixtures import SSE_PACKAGE

STATE = {
    "version": 4,
    "fields": {},
    "intakeItems": {},
    "generatedBlocks": {},
    "tableBlocks": {},
}
EXPECTED = ("climate_change.gov_structure",)
RESULTS = [
    {
        "blockId": EXPECTED[0],
        "kind": "paragraph",
        "status": "ready",
        "variants": [{"displayTitle": None, "content": "生成正文"}],
    }
]


@pytest.fixture
def account(workbench):
    return workbench[1].account_id


async def _report(database, account_id):
    return await reports_dal.create_report(
        database,
        account_id=account_id,
        title="批次测试",
        report_type="lightweight",
        report_profile_id="sse_zh_hans@1",
        data_classification="customer",
        contract_version=contract_version(SSE_PACKAGE),
        initial_state=StoredReportStateV4.model_validate(STATE),


    )


async def _reserve(database, account_id, report_id, seq, *, key=None):
    return await reserve_batch(
        database,
        account_id=account_id,
        report_id=report_id,
        section_key="climate_change",
        expected_block_ids=EXPECTED,
        idempotency_key=key or uuid4(),
        base_state_seq=seq,
        input_fingerprint="a" * 64,
    )


async def test_section_can_be_regenerated_past_the_retired_limit(database, account):
    report = await _report(database, account)
    batch = await _reserve(database, account, report.id, 1)
    assert batch.mode == "initial"
    seq = await complete_batch(database, batch=batch, results=RESULTS, package=SSE_PACKAGE)

    failed = await _reserve(database, account, report.id, seq)
    await fail_batch(database, failed.id, "block_failed")
    assert (await reports_dal.get_state(database, account, report.id)).state_seq == seq

    for _ in range(11):
        batch = await _reserve(database, account, report.id, seq)
        assert batch.mode == "regeneration"
        seq = await complete_batch(database, batch=batch, results=RESULTS, package=SSE_PACKAGE)

    state = await reports_dal.get_state(database, account, report.id)
    assert state.state_seq == 13
    assert EXPECTED[0] in state.state["generatedBlocks"]


async def test_active_batch_reserves_section_and_expired_lease_releases(database, account):
    report = await _report(database, account)
    active = await _reserve(database, account, report.id, 1)
    with pytest.raises(GenerationAlreadyRunningError):
        await _reserve(database, account, report.id, 1)
    await write_sql(database,
        "update section_regeneration_batches set lease_expires_at = ?2 where id = ?1",
        active.id,
        datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    replacement = await _reserve(database, account, report.id, 1)
    assert replacement.mode == "initial"
    assert (
        await read_value(database,
            "select status from section_regeneration_batches where id = ?1", active.id
        )
        == "failed"
    )


async def test_expired_batch_cannot_patch_report_even_without_replacement(
    database, account
):
    report = await _report(database, account)
    batch = await _reserve(database, account, report.id, 1)
    await write_sql(database,
        "update section_regeneration_batches set lease_expires_at = ?2 where id = ?1",
        batch.id,
        datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    with pytest.raises(GenerationBatchStatusConflictError):
        await complete_batch(database, batch=batch, results=RESULTS, package=SSE_PACKAGE)
    state = await reports_dal.get_state(database, account, report.id)
    assert state.state["generatedBlocks"] == {}
    assert (
        await read_value(database,
            "select status from section_regeneration_batches where id = ?1", batch.id
        )
        == "failed"
    )


async def test_state_conflict_fails_batch_without_patching_report(database, account):
    report = await _report(database, account)
    batch = await _reserve(database, account, report.id, 1)
    await reports_dal.put_state(
        database, account, report.id, {**STATE, "fields": {"x": 1}}, 1
    )
    with pytest.raises(GenerationStateConflictError):
        await complete_batch(database, batch=batch, results=RESULTS, package=SSE_PACKAGE)
    state = await reports_dal.get_state(database, account, report.id)
    assert state.state["fields"] == {"x": 1}
    assert state.state["generatedBlocks"] == {}
    assert (
        await read_value(database,
            "select status from section_regeneration_batches where id = ?1", batch.id
        )
        == "failed"
    )


async def test_idempotency_replay_and_cross_report_reuse_rejected(database, account):
    first = await _report(database, account)
    second = await _report(database, account)
    key = uuid4()
    batch = await _reserve(database, account, first.id, 1, key=key)
    await complete_batch(database, batch=batch, results=RESULTS, package=SSE_PACKAGE)
    replay = await _reserve(database, account, first.id, 1, key=key)
    assert replay.replayed is True and replay.id == batch.id
    with pytest.raises(GenerationIdempotencyConflictError):
        await _reserve(database, account, second.id, 1, key=key)


async def test_latest_successful_input_fingerprint_reads_the_frozen_value(database, account):
    """读取最近一次成功批次冻结的输入指纹。

    回归 2026-09-16：该查询按 `created_at` 排序，而本表根本没有这一列
    （只有 `started_at`/`finished_at`），任何调用都会因缺列变成 500——`generation-freshness` 端点因此在报告正文页整条路径上不可用。
    此前该函数零测试覆盖，缺列才得以随仓发布。

    本用例真连数据库，SQL 里的列名错误无处可藏；只断言取到的是最近一次
    **成功**批次的指纹，不重复断言排序实现。
    """
    report = await _report(database, account)

    assert (
        await latest_successful_input_fingerprint(
            database, report_id=report.id, section_key="climate_change"
        )
        is None
    )

    first = await reserve_batch(
        database,
        account_id=account,
        report_id=report.id,
        section_key="climate_change",
        expected_block_ids=EXPECTED,
        idempotency_key=uuid4(),
        base_state_seq=1,
        input_fingerprint="b" * 64,
    )
    seq = await complete_batch(database, batch=first, results=RESULTS, package=SSE_PACKAGE)

    assert (
        await latest_successful_input_fingerprint(
            database, report_id=report.id, section_key="climate_change"
        )
        == "b" * 64
    )

    # 失败批次不得改写「最近一次成功」的答案。
    later = await reserve_batch(
        database,
        account_id=account,
        report_id=report.id,
        section_key="climate_change",
        expected_block_ids=EXPECTED,
        idempotency_key=uuid4(),
        base_state_seq=seq,
        input_fingerprint="c" * 64,
    )
    await fail_batch(database, later.id, "deliberate")

    assert (
        await latest_successful_input_fingerprint(
            database, report_id=report.id, section_key="climate_change"
        )
        == "b" * 64
    )
