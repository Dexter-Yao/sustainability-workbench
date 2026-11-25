# ABOUTME(en): Shared pure context, row anchors and normalization for model-facing table tasks.
from __future__ import annotations

from sustainability_desk.contract.compiled_definition import load_compiled_report_definition
from sustainability_desk.contract.knowledge_packages import knowledge_package_of
from sustainability_desk.contract.loader import assessment_vocabulary
from sustainability_desk.contract.models import Block, Report
from sustainability_desk.contract.topic_registry import load_topic_contract
from sustainability_desk.contract.visibility import visible, visible_block_in_report
from sustainability_desk.llm.prompts import ModelContext, build_model_context
from sustainability_desk.llm.table_schema import RowSeed
from sustainability_desk.material.intake.file_agent_contract import FileMaterial
from sustainability_desk.material.mapping.decisions import BlockMaterialDecision


def _template_report(instance_report: Report) -> Report:
    """服务端模板态 Report：表结构、生成元数据与显隐条件均以服务端契约为准。

    The template is the instance report's own knowledge package; there is no default package.
    """
    from sustainability_desk.llm.generate import _template

    return _template(knowledge_package_of(instance_report))


def _resolve_block(block_id: str, instance_report: Report) -> tuple[Block, Report]:
    """取服务端模板表块；实例 Report 只提供事实值与当前章节装配状态。"""
    template = _template_report(instance_report)
    return template.find_block(block_id), template


def _build_table_model_context(
    block: Block,
    template: Report,
    instance_report: Report,
    *,
    row_seed: RowSeed | None = None,
    mapped_file_materials: tuple[FileMaterial, ...] = (),
    block_material_decision: BlockMaterialDecision | None = None,
) -> ModelContext:
    """生产表格使用编译关系；合成单测块只回退到其局部 typed Report。"""

    definition = load_compiled_report_definition(knowledge_package_of(instance_report))
    return build_model_context(
        block,
        template,
        instance_report,
        definition=(definition if f"block/{block.id}" in definition.nodes_by_id else None),
        row_seed=row_seed,
        mapped_file_materials=mapped_file_materials,
        block_material_decision=block_material_decision,
    )


def prepare_table_model_context(
    block_id: str,
    instance_report: Report,
    *,
    mapped_file_materials: tuple[FileMaterial, ...] = (),
    block_material_decision: BlockMaterialDecision | None = None,
) -> ModelContext:
    """使用正式模板与当前报告建立表格生成的权威 ModelContext。"""
    block, template = _resolve_block(block_id, instance_report)
    _ensure_generative_table(block)
    _ensure_instance_visible(block_id, block, instance_report)
    return _build_table_model_context(
        block,
        template,
        instance_report,
        mapped_file_materials=mapped_file_materials,
        block_material_decision=block_material_decision,
    )


def _ensure_generative_table(block: Block) -> None:
    if block.type != "table" or block.table is None:
        raise ValueError(f"块 {block.id} 不是表块")
    if block.blockType not in ("generative", "constrained") or block.generation is None:
        raise ValueError(f"块 {block.id} 不是可生成表（blockType={block.blockType}）")


def _ensure_instance_visible(block_id: str, block: Block, instance_report: Report) -> None:
    try:
        instance_report.find_block(block_id)
    except KeyError as exc:
        raise ValueError("该表格当前不在报告中；请先完成对应章节装配后再生成。") from exc
    if not visible_block_in_report(instance_report, block_id) or not visible(block, instance_report):
        raise ValueError("该表格当前不可见；请先完成对应前置填写后再生成。")


def _fixed_row_seeds(block: Block) -> list[RowSeed]:
    """从块契约读取固定行种子；存在时不再调用 AI 定行。"""
    seeds = block.generation.fixedRowSeeds if block.generation and block.generation.fixedRowSeeds else None
    if not seeds:
        return []
    return [
        RowSeed(theme=seed.theme, category=seed.category, driver_hint=seed.driver_hint)
        for seed in seeds
    ]


def _assessment_iro_row_seeds(block: Block, instance_report: Report) -> list[RowSeed] | None:
    """由评分结果确定 IRO 表的议题行；模型不可自行增删或改名。"""
    if block.table is None or block.table.rowSource != "assessment_iro":
        return None
    if instance_report.assessment is None:
        return []
    package = knowledge_package_of(instance_report)
    registry = load_topic_contract(package).assessmentTopicsById
    materiality_labels = assessment_vocabulary(package).materiality
    rows: list[RowSeed] = []
    for result in instance_report.assessment.topics:
        if result.determination != "scored" or result.materiality not in {"dual", "financial"}:
            continue
        topic = registry.get(result.assessmentTopicId)
        if topic is None:
            raise ValueError(f"IRO 表遇到未知评分议题：{result.assessmentTopicId}")
        rows.append(
            RowSeed(
                theme=topic.name,
                category=getattr(materiality_labels, result.materiality),
            )
        )
    return rows


def _apply_fixed_seed_cells(block: Block, row_seed: RowSeed, cells: dict[str, object]) -> dict[str, object]:
    """固定行表由系统写入行主题和归类，LLM 只负责补全说明类单元格。"""
    has_system_row_seed = bool(_fixed_row_seeds(block)) or (
        block.table is not None and block.table.rowSource == "assessment_iro"
    )
    if not has_system_row_seed:
        return cells
    normalized = dict(cells)
    col_keys = {col.key for col in block.table.colDefs} if block.table else set()
    for key in ("risk_name", "risk_type", "iro_topic"):
        if key in col_keys:
            normalized[key] = row_seed.theme
            break
    if row_seed.category and "risk_category" in col_keys:
        normalized["risk_category"] = row_seed.category
    return normalized


def _normalize_generated_table_cells(block: Block, cells: dict[str, object]) -> dict[str, object]:
    """对高确定性表格列做最小归一化；写回后用户仍可在前端删改。

    A ``presetFullCoverage`` multi-select column is filled with every option by the system:
    the contract, not the model, decides that the row spans the whole option set.
    """
    if not block.table:
        return cells
    normalized = dict(cells)
    for col in block.table.colDefs:
        if col.presetFullCoverage and col.cellType == "multi_select" and col.options:
            normalized[col.key] = list(col.options)
    return normalized
