# ABOUTME(en): Projects validated generation results into the shared V4 report state.
from __future__ import annotations

from typing import Any

from sustainability_desk.contract.compiled_definition import load_compiled_report_definition
from sustainability_desk.contract.knowledge_packages import KnowledgePackage
from sustainability_desk.contract.section_titles import paragraph_fingerprint
from sustainability_desk.contract.stored_report_state import StoredTableRow


def material_gated_block_ids(package: KnowledgePackage) -> frozenset[str]:
    """按报告合同声明 omit_if_unsupported 的块集合；受控省略资格以合同为准，不信任结果自述。

    整节重写的 fail-closed 前置也用本函数判定「本节是否含门控块」——两处若各用一套口径
    （一处读编译合同、一处嗅探运行期 selector），迟早在某个块上给出相反答案。
    """

    return frozenset(
        contract.block_id
        for contract in load_compiled_report_definition(package).generation_contracts.values()
        if contract.absence_behavior == "omit_if_unsupported"
    )


_TABLE_ROW_KEYS = frozenset(
    {"type", "headerRow", "state", "origin", "generation", "appears_when", "children"}
)
_TABLE_CELL_KEYS = frozenset(
    {"type", "colKey", "value", "options", "colSpan", "rowSpan", "cellState", "children"}
)


def _stored_table_rows(rows: list[Any]) -> list[dict[str, Any]]:
    """将运行时表格节点投影为 V4 可持久化行，拒绝未声明的模型或模板字段。"""

    stored_rows: list[dict[str, Any]] = []
    for index, raw_row in enumerate(rows):
        if not isinstance(raw_row, dict):
            raise ValueError(f"表格第 {index + 1} 行不是对象")
        unknown_row_keys = set(raw_row) - _TABLE_ROW_KEYS
        if unknown_row_keys:
            raise ValueError(f"表格第 {index + 1} 行包含未声明字段")
        raw_cells = raw_row.get("children")
        if not isinstance(raw_cells, list):
            raise ValueError(f"表格第 {index + 1} 行缺少单元格")
        cells: list[dict[str, Any]] = []
        for cell_index, raw_cell in enumerate(raw_cells):
            if not isinstance(raw_cell, dict):
                raise ValueError(f"表格第 {index + 1} 行第 {cell_index + 1} 格不是对象")
            unknown_cell_keys = set(raw_cell) - _TABLE_CELL_KEYS
            if unknown_cell_keys:
                raise ValueError(f"表格第 {index + 1} 行第 {cell_index + 1} 格包含未声明字段")
            cells.append(
                {
                    key: raw_cell[key]
                    for key in ("type", "colKey", "value", "options", "colSpan", "rowSpan", "cellState")
                    if key in raw_cell
                }
            )
        row_payload = {
            key: raw_row[key]
            for key in ("type", "headerRow", "state", "origin")
            if key in raw_row
        }
        row_payload["children"] = cells
        try:
            stored = StoredTableRow.model_validate(row_payload)
        except ValueError as error:
            raise ValueError(f"表格第 {index + 1} 行不符合持久化合同") from error
        stored_rows.append(stored.model_dump(mode="json", by_alias=True))
    return stored_rows


def _is_allowed_omission(
    item: dict[str, Any], *, allow_contract_omissions: bool, package: KnowledgePackage
) -> bool:
    """带理由的受控省略算成功：证据门控块按合同恒可省略，表格省略只在自动建报语义下允许。"""

    if item.get("status") != "omitted":
        return False
    if not (isinstance(item.get("reason"), str) and item["reason"].strip()):
        return False
    if item.get("blockId") in material_gated_block_ids(package):
        return True
    return allow_contract_omissions and item.get("kind") == "table"


def unsuccessful_generation_results(
    results: list[dict[str, Any]],
    *,
    allow_contract_omissions: bool,
    package: KnowledgePackage,
) -> list[dict[str, Any]]:
    """返回未成功生成的结果项；成功语义与 apply_generation_results 共用本判定。"""

    return [
        item
        for item in results
        if item.get("status") != "ready"
        and not _is_allowed_omission(
            item, allow_contract_omissions=allow_contract_omissions, package=package
        )
    ]


def apply_generation_results(
    state: dict[str, Any],
    expected_block_ids: tuple[str, ...],
    results: list[dict[str, Any]],
    *,
    package: KnowledgePackage,
    company_business_summary: str | None = None,
    allow_contract_omissions: bool = False,
) -> dict[str, Any]:
    """只把完整整节结果原子投影进 V4；标题与其正文候选不可拆分。

    自动建报可显式持久化“无数据行”的表格省略；常规整节重写仍保持
    ``ready`` 全成功门槛，避免意外改变已有工作台的失败语义。
    """
    by_id = {item.get("blockId"): item for item in results}
    if set(by_id) != set(expected_block_ids) or len(by_id) != len(results):
        raise ValueError("整节生成结果与服务端块清单不一致")
    if unsuccessful_generation_results(
        results, allow_contract_omissions=allow_contract_omissions, package=package
    ):
        raise ValueError("整节存在未成功生成的块")

    patched = dict(state)
    generated = dict(patched.get("generatedBlocks") or {})
    tables = dict(patched.get("tableBlocks") or {})
    section_titles = dict(patched.get("sectionTitles") or {})
    for block_id in expected_block_ids:
        item = by_id[block_id]
        if item.get("kind") == "table":
            if _is_allowed_omission(
                item, allow_contract_omissions=allow_contract_omissions, package=package
            ):
                tables[block_id] = {
                    "children": [],
                    "state": "omitted",
                }
                continue
            rows = item.get("rows")
            if not isinstance(rows, list):
                raise ValueError(f"表格块 {block_id} 缺少 rows")
            tables[block_id] = {
                "children": _stored_table_rows(rows),
                "state": "ready",
            }
            continue
        if _is_allowed_omission(
            item, allow_contract_omissions=allow_contract_omissions, package=package
        ):
            # 证据门控段落的受控省略：state 即处置，正文为空；renderability 据此
            # 让所在内容单元从正文与目录消失。
            generated[block_id] = {"state": "omitted"}
            continue
        variants = item.get("variants")
        if (
            not isinstance(variants, list)
            or not variants
            or not isinstance(variants[0], dict)
        ):
            raise ValueError(f"段落块 {block_id} 缺少正文候选")
        selected = variants[0]
        content = selected.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError(f"段落块 {block_id} 缺少正文候选")
        generated[block_id] = {
            "content": [{"kind": "text", "text": content}],
            "state": "ready",
        }
        title_section_key = item.get("titleSectionKey")
        display_title = selected.get("displayTitle")
        if title_section_key is not None:
            if not isinstance(display_title, str) or not display_title.strip():
                raise ValueError(f"段落块 {block_id} 缺少配对标题")
            section_titles[title_section_key] = {
                "text": display_title.strip(),
                "origin": "generated",
                "inputFingerprint": paragraph_fingerprint(
                    [{"kind": "text", "text": content}]
                ),
            }
    patched["generatedBlocks"] = generated
    patched["tableBlocks"] = tables
    patched["sectionTitles"] = section_titles
    if company_business_summary:
        fields = dict(patched.get("fields") or {})
        fields["company_business_summary"] = company_business_summary
        patched["fields"] = fields
    return patched
