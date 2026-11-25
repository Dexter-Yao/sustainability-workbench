# ABOUTME: 资料集合快照「当前性」持久化回归——同指纹幂等重建必须刷新确认时间，
# ABOUTME: 用户改回旧资料组合后 latest_material_set_snapshot 指向重建的那套而非按首建时间误判。
from __future__ import annotations

from sustainability_desk.persistence.sqlite_db import fetch_value

from sqlite_test_support import create_report, write_sql

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest

from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.material.mapping.snapshot import (
    build_material_set_snapshot,
)
from sustainability_desk.persistence import material_agent_pipeline as pipeline_dal
from knowledge_package_fixtures import SSE_PACKAGE

STATE_V4 = {"version": 4, "fields": {}, "intakeItems": {}, "generatedBlocks": {}, "tableBlocks": {}}


@dataclass(frozen=True)
class _Principal:
    account_id: UUID
    report_id: UUID
    workspace_id: UUID


@pytest.fixture
async def principal(database, workbench):
    account_id = workbench[1].account_id
    summary = await create_report(database, account_id)
    workspace_id = await database.write(lambda connection: fetch_value(
        connection,
        "INSERT INTO material_workspaces(account_id, report_id, adapter_id, contract_version) VALUES (?, ?, ?, ?) RETURNING id",
        account_id, summary.id, "test-adapter", contract_version(SSE_PACKAGE),
    ))
    return _Principal(account_id, summary.id, workspace_id)


async def _store(database, principal: _Principal):
    snapshot = build_material_set_snapshot(report_id=principal.report_id, members=())
    return await pipeline_dal.store_material_set_snapshot(
        database,
        account_id=principal.account_id,
        workspace_id=principal.workspace_id,
        snapshot=snapshot,
    )


async def test_rebuilding_prior_fingerprint_makes_it_latest_again(database, principal):
    """空集与非空集交替确认：重建旧指纹后它必须重新成为「当前快照」。"""
    empty_first = await _store(database, principal)

    # 中间出现另一个指纹的快照（伪造成员指纹即可制造不同 input_fingerprint）。
    other_fingerprint = "b" * 64
    await write_sql(database,
        """
        insert into material_set_snapshots (
          id, account_id, report_id, workspace_id, input_fingerprint, snapshot_payload, created_at
        ) values (?1, ?2, ?3, ?4, ?5, ?6, utc_now())
        """,
        uuid4(),
        principal.account_id,
        principal.report_id,
        principal.workspace_id,
        other_fingerprint,
        {"marker": "other"},
    )
    # 用户改回最初的资料组合：同指纹幂等重建。
    rebuilt = await _store(database, principal)
    # 身份不变（幂等），确认时间刷新。
    assert rebuilt.snapshot.snapshot_id == empty_first.snapshot.snapshot_id

    latest = await pipeline_dal.latest_material_set_snapshot(
        database, account_id=principal.account_id, report_id=principal.report_id
    )
    assert latest is not None
    assert latest.snapshot.input_fingerprint == rebuilt.snapshot.input_fingerprint
    assert latest.snapshot.input_fingerprint != other_fingerprint
