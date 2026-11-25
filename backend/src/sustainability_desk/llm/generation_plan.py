# ABOUTME(en): The shared, model-independent generation targets and material admission rules.
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from sustainability_desk.contract.evidence_resolution import generation_has_gate_opening_evidence
from sustainability_desk.contract.models import Block, MaterialGatedGenerationEvidenceSelector, Report, Section
from sustainability_desk.contract.visibility import visible
from sustainability_desk.material.intake.file_agent_contract import FileMaterial
from sustainability_desk.material.mapping.decisions import BlockMaterialDecision


class BlockMappedEvidence(BaseModel):
    """一个 Block 经 Harness 验证后可见的 FileMaterial、决定与文件路由处置。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    materials: tuple[FileMaterial, ...] = ()
    decision: BlockMaterialDecision | None = None
    file_routing_disposition: Literal[
        "mapping_decision",
        "no_applicable_file_dossier",
    ] = "no_applicable_file_dossier"


def _is_generable(block: Block) -> bool:
    """可生成块：blockType 为 constrained/generative 且带生成规格。生成次数上限由前端「整节重写」统一约束。"""
    return block.blockType in ("constrained", "generative") and block.generation is not None


def _material_gate_verdict(
    block: Block,
    instance_report: Report,
    mapped: BlockMappedEvidence,
) -> dict[str, str] | None:
    """证据门控块（material_gated selector）在文件资料与 intake 答案均缺席时受控省略。

    「或」语义：Mapping 判定 supported/partially_supported，或声明的 intakeItems 有
    实质答案，任一满足即照常生成（返回 None）；两者皆无时返回两条门控臂的判定依据，
    由调用方置 omitted 并写入块级 span——trace 必须能直答「这个块为什么消失」。
    判定发生在 Mapping 完成之后、模型调用之前，属确定性 Harness 裁剪，不交给模型。
    """

    selector = block.generation.inputs.evidence if block.generation else None
    if not isinstance(selector, MaterialGatedGenerationEvidenceSelector):
        return None
    if mapped.decision is not None and mapped.decision.disposition in {
        "supported",
        "partially_supported",
    }:
        return None
    intake_declared = bool(selector.intakeItems)
    if intake_declared and generation_has_gate_opening_evidence(
        instance_report,
        intake_item_ids=tuple(selector.intakeItems),
    ):
        return None
    return {
        "sustainability_desk.material_gate.file_arm": (
            mapped.decision.disposition
            if mapped.decision is not None
            else "no_decision"
        ),
        "sustainability_desk.material_gate.intake_arm": (
            "no_substantive_answer" if intake_declared else "not_declared"
        ),
    }


def _title_section_key(report: Report, block_id: str) -> str | None:
    def walk(sections: list[Section]) -> str | None:
        for section in sections:
            declaration = section.titleGeneration
            if declaration is not None and declaration.sourceBlockId == block_id:
                return section.key
            found = walk(section.children or [])
            if found is not None:
                return found
        return None

    return walk(report.sections)


def _section_blocks(section: Section, report: Report) -> list[Block]:
    if not visible(section, report):
        return []
    blocks = list(section.blocks)
    for child in section.children or []:
        blocks.extend(_section_blocks(child, report))
    return blocks


def blocks_for_section(instance_report: Report, section_key: str) -> list[Block]:
    """返回服务端合同中某工作台页面的全部可见可生成块；页面不存在时返回空。"""
    scoped = _blocks_for_scope(instance_report, section_key)
    return [
        block
        for block in scoped
        if _is_generable(block) and visible(block, instance_report)
    ]


def blocks_for_report(instance_report: Report) -> list[Block]:
    """返回完整报告中当前可见且具有生成合同的 Block。"""

    return [
        block
        for block in _blocks_for_scope(instance_report, None)
        if _is_generable(block) and visible(block, instance_report)
    ]


def _blocks_for_scope(instance_report: Report, section_key: str | None) -> list[Block]:
    if not section_key:
        out: list[Block] = []
        for section in instance_report.sections:
            out.extend(_section_blocks(section, instance_report))
        return out

    def walk(sections: list[Section]) -> Section | None:
        for section in sections:
            if not visible(section, instance_report):
                continue
            if section.key == section_key:
                return section
            found = walk(section.children or [])
            if found:
                return found
        return None

    section = walk(instance_report.sections)
    if section is None:
        return []
    return _section_blocks(section, instance_report)
