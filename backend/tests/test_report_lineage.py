# ABOUTME(en): Checks persisted lineage and the user projection against report and source state on SQLite.
from __future__ import annotations

from uuid import uuid4

import pytest

from sqlite_test_support import create_report, read_row, reserve_file, write_sql
from sustainability_desk.contract.report_lineage import ReportLineageEdge
from sustainability_desk.material.intake.models import (
    DocxParagraphLocator, UserFileDeclaration, ValidatedMaterialFile,
)
from sustainability_desk.persistence.report_lineage import append_edges, get_projection


@pytest.fixture
async def lineage_source(database, workbench):
    account_id = workbench[1].account_id
    report = await create_report(database, account_id)
    _, source, _ = await reserve_file(
        database, account_id, report,
        ValidatedMaterialFile(
            filename="气候制度.docx", kind="docx", size_bytes=10, sha256="a" * 64,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        UserFileDeclaration(role="semantic_material", description="", topic_tags=["climate_change"]),
    )
    return account_id, report, source


async def test_append_edge_persists_only_reference_and_locator_contract(database, lineage_source) -> None:
    account_id, report, source = lineage_source
    edge = ReportLineageEdge(
        report_id=report.id,
        adapter_id="simplified-report-input@2",
        edge_kind="source_fragment_to_fact",
        from_kind="material_fragment",
        from_ref=f"{source.id}:paragraph-3",
        to_kind="material_fact",
        to_ref=str(uuid4()),
        decision="confirmed",
        reason_code="deterministic_fact_confirmed",
        explanation="资料片段满足确定性确认规则。",
        source_id=source.id,
        source_sha256=source.sha256,
        fragment_id="paragraph-3",
        fragment_locator=DocxParagraphLocator(paragraph_index=3),
    )
    await database.write(lambda connection: append_edges(connection, account_id=account_id, edges=(edge, edge)))

    row = await read_row(database, "SELECT * FROM report_lineage_edges WHERE id = ?", edge.id)
    assert row["fragment_id"] == "paragraph-3"
    assert row["fragment_locator"] == {"kind": "docx_paragraph", "paragraph_index": 3}
    assert "object_path" not in row.keys()
    assert source.object_path not in repr(tuple(row))


async def test_projection_marks_later_report_revision_and_deleted_source_without_losing_history(database, lineage_source) -> None:
    account_id, report, source = lineage_source
    edge = ReportLineageEdge(
        report_id=report.id,
        adapter_id="simplified-report-input@2",
        edge_kind="report_input_to_block",
        from_kind="report_input",
        from_ref="climate.q_training_activities",
        to_kind="report_block",
        to_ref="climate_change.training",
        decision="auto_applied",
        reason_code="compiled_input_consumer",
        explanation="当前 Block 消费该受控输入。",
        source_id=source.id,
        source_sha256=source.sha256,
        fragment_id="paragraph-3",
        fragment_locator=DocxParagraphLocator(paragraph_index=3),
        report_state_seq=3,
    )
    await database.write(lambda connection: append_edges(connection, account_id=account_id, edges=(edge,)))
    await write_sql(database, "UPDATE report_states SET state_seq = 4 WHERE report_id = ?", report.id)
    await write_sql(database, "UPDATE material_sources SET status = 'deleted', deleted_at = utc_now() WHERE id = ?", source.id)

    projection = await get_projection(database, account_id=account_id, report_id=report.id)
    assert projection.edges[0].status == "stale"
    assert projection.edges[0].source_name == "气候制度.docx"
    assert len(projection.blocks) == 1
    block = projection.blocks[0]
    assert block.status == "changed_after_generation"
    assert block.source_count == block.input_count == 1
    assert block.generated_report_state_seq == 3
