# ABOUTME(en): Replays a synthetic HKEX report from an empty project through the normal plugin tools.
# ABOUTME(en): Acceptance can reuse these tool inputs against the installed Codex App Server.
from __future__ import annotations

from base64 import b64decode
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from typing import Any, Protocol
from zipfile import ZipFile

from docx import Document
from local_e2e_fixture import load_local_e2e_fixture_recipe
from plugin_acceptance import JINLI, OVERSIGHT, OVERSIGHT_DOC, PROGRESS, STRATEGY, STRATEGY_DOC
from sustainability_desk.plugin_integration.chapter_tasks import block_ref
from sustainability_desk.plugin_integration.mcp_server import WorkbenchServer
from sustainability_desk.plugin_integration.references import reference

ASSETS = Path(__file__).resolve().parents[2] / "plugins/codex/report-editor"
SUPPLIERS_DOC = "2025年度供應商名錄及評核記錄.docx"
SUPPLY_RISK = "supply_chain.iro_engagement_and_risk"
FILE_ANSWERS = {"board_statement.q_oversight", "board_statement.q_management_approach"}
IRO = "sm.iro_table"
COMPANY = "company_intro.body"
REPLAY_PARAGRAPHS = {
    OVERSIGHT: "工作小組每半年向董事會提交書面匯報，內容包括目標進度和重大事項。",
    STRATEGY: "董事會確立合規營運、綠色製造及以人為本的管理方針，並審視重要性評估結果。",
    PROGRESS: "董事會每年 9 月檢討目標進度，並可按業務發展調整目標。",
    COMPANY: "晉澧精密工業控股有限公司從事精密金屬沖壓件、連接器及組裝模組的研發、製造及銷售。",
    SUPPLY_RISK: "集團結合日常評核與現場審核，了解供應商在環境管理和勞工安排方面的表現，並跟進審核發現。",
}
IRO_REPLAY = {
    "氣候變化": ("暴雨可能影響附近的社區和道路通行。", "極端天氣可能中斷廠房作業及物流。"),
    "排放物": ("製程排放可能影響周邊的空氣質素。", "排放要求收緊可能增加監測及治理成本。"),
    "能源管理": ("降低用電需求有潛力減少間接溫室氣體排放。", "電力成本波動可能增加生產開支。"),
    "僱傭": ("穩定且公平的工作條件有助員工福祉。", "技術人員流失可能增加招聘及交接成本。"),
    "健康與安全": ("設備操作不當可能令作業人員受傷。", "工傷事故可能造成停工並增加營運成本。"),
    "供應鏈管理": ("上游生產活動可能影響工人及當地環境。", "供應商管理不足可能造成原材料供應中斷。"),
    "產品責任": ("零件缺陷可能影響下游產品的使用安全。", "品質事故可能帶來退貨、維修及信譽損失。"),
    "反貪污": ("利益衝突可能削弱公平交易及商業信任。", "不當交易可能令公司承受合規及聲譽風險。"),
}


class CallTool(Protocol):
    """Call the normal MCP tool safely from either test transport."""

    def __call__(self, name: str, **args: Any) -> dict: ...


def success(call: CallTool, name: str, **args: Any) -> dict:
    """Assert the actual tool allowed the step and return its receipt."""
    result = call(name, **args)
    assert not result.get("isError"), (name, result.get("structuredContent"))
    return result


def collect_jinli(call: CallTool, project: Path) -> tuple[dict, dict]:
    """Select original documents, approve user facts and map source excerpts."""
    assert not list(project.iterdir())
    status = success(call, "get_report_status")["structuredContent"]
    assert status["stage"] == "not_started" and status["revision"] is None
    opened = success(call, "open_report", interactionLocale="zh-Hans")
    assert opened["structuredContent"] == {"opened": True}
    assert opened["_meta"]["setup"] is True and opened["_meta"]["interactionLocale"] == "zh-Hans"
    token = opened["_meta"]["panelToken"]
    for name in (OVERSIGHT_DOC, STRATEGY_DOC, SUPPLIERS_DOC):
        copyfile(JINLI / "materials_docx" / name, project / name)
    report = success(call, "start_report", panelToken=token, selectedFiles=[OVERSIGHT_DOC])["_meta"]["report"]
    access = {"panelToken": token, "reportId": report["reportId"]}
    assert report["language"] == "zh-Hant"
    report = success(call, "select_report_sources", **access, revision=report["revision"],
                     selectedFiles=[OVERSIGHT_DOC, STRATEGY_DOC, SUPPLIERS_DOC])["_meta"]["report"]
    revision = report["revision"]
    status = success(call, "get_report_status")["structuredContent"]
    assert status["stage"] == "collecting" and status["evidence"]["needsAnswer"] == 3
    assert any(action["kind"] == "answer_input" for action in status["nextActions"])
    assert call("export_word", **access, revision=revision)["structuredContent"]["code"] == "EXPORT_BLOCKED"

    recipe = load_local_e2e_fixture_recipe(JINLI / "jinli_report_inputs.zh-Hant.yaml")
    base_answers = {
        "field.company_registered_name": recipe.reportingEntity,
        "field.reporting_year": recipe.reportingYear,
        "field.report_period_start": f"{recipe.reportingYear}-01-01",
        "field.report_period_end": f"{recipe.reportingYear}-12-31",
        "field.consolidation_scope": recipe.consolidationScope,
    }
    answers = [{"ref": reference("input", key), "answer": value} for key, value in base_answers.items()]
    metrics = {}
    for write in recipe.inputWrites:
        if write.target_key in FILE_ANSWERS:
            continue
        if write.target_key.startswith("metric."):
            metrics[reference("metric", write.target_key.removeprefix("metric."))] = {
                "value": write.answer, "note": write.supplement,
            }
        else:
            answers.append({"ref": reference("input", write.target_key),
                            "answer": write.answer, "supplement": write.supplement})
    scores = [{"ref": reference("topic", key), "financial": score.financialScore, "impact": score.impactScore}
              for key, score in recipe.assessmentScores.items()]
    catalog_refs = {
        item["ref"]
        for area in ("report", "questions", "assessment", "metrics")
        for item in success(call, "list_report_inputs", revision=revision, area=area)["structuredContent"]["items"]
    }
    assert {item["ref"] for item in answers + scores} | metrics.keys() <= catalog_refs
    proposed = success(call, "propose_report_inputs", revision=revision, interactionLocale="en", inputs={
        "answers": answers, "assessment": scores,
        "metrics": {"values": metrics, "greenhouseGasAccountingStandard": recipe.greenhouseGasAccountingStandard},
    })
    assert proposed["structuredContent"] == {"opened": True}
    assert proposed["_meta"]["interactionLocale"] == "en" and proposed["_meta"]["report"]["language"] == "zh-Hant"
    assert success(call, "get_report_status")["structuredContent"]["revision"] == revision
    proposal = proposed["_meta"]["inputProposal"]
    assert len(proposal["rows"]) == len(answers) + len(scores) + len(metrics) + 1
    assert call("save_report_inputs", **access, revision=revision,
                proposalId="unapproved")["structuredContent"]["code"] == "INPUT_PROPOSAL_CHANGED"
    report = success(call, "save_report_inputs", **access, revision=revision, proposalId=proposal["id"])["_meta"]["report"]
    revision = report["revision"]
    assert report["company"] == recipe.reportingEntity
    sources = {item["label"]: item["ref"] for item in success(call, "list_report_sources", revision=revision)
               ["structuredContent"]["sources"]}
    assert set(sources) == {OVERSIGHT_DOC, STRATEGY_DOC, SUPPLIERS_DOC}
    assert call("read_selected_source", revision=revision, sourceRef="unknown")["structuredContent"]["code"] == "SOURCE_NOT_SELECTED"
    excerpts = success(call, "read_selected_source", revision=revision, sourceRef=sources[OVERSIGHT_DOC],
                       firstOrdinal=25, limit=2)["structuredContent"]["excerpts"]
    assert len(excerpts) == 2 and "董事會" in excerpts[0]["text"]
    supplier = success(call, "read_selected_source", revision=revision, sourceRef=sources[SUPPLIERS_DOC],
                       firstOrdinal=12, limit=1)["structuredContent"]["excerpts"]
    assert len(supplier) == 1 and "現場審核" in supplier[0]["text"]
    citations = {
        block_ref(OVERSIGHT): [{"sourceRef": sources[OVERSIGHT_DOC], "ordinals": [6, 25, 26]}],
        block_ref(STRATEGY): [{"sourceRef": sources[STRATEGY_DOC], "ordinals": [9, 17, 18, 19]}],
        block_ref(SUPPLY_RISK): [{"sourceRef": sources[SUPPLIERS_DOC], "ordinals": [12]}],
    }
    conflict = success(call, "set_file_evidence", revision=revision, citations=citations,
                       conflictingTasks=[block_ref(OVERSIGHT)])["structuredContent"]
    current = success(call, "get_report_status")["structuredContent"]
    assert current["stage"] == "collecting" and current["evidence"]["hasConflict"] == 1
    assert call("prepare_paragraph", revision=conflict["revision"], taskRef=block_ref(OVERSIGHT))[
        "structuredContent"]["code"] == "EVIDENCE_CONFLICT"
    still_flagged = success(call, "set_file_evidence", revision=conflict["revision"], citations=citations)["structuredContent"]
    assert success(call, "get_report_status")["structuredContent"]["evidence"]["hasConflict"] == 1
    decision = {"revision": still_flagged["revision"], "blockId": OVERSIGHT}
    assert call("resolve_evidence_conflict", **(access | {"panelToken": "invalid"}), **decision)[
        "structuredContent"]["code"] == "PANEL_REQUIRED"
    success(call, "resolve_evidence_conflict", **access, **decision)
    return access, success(call, "get_report_status")["structuredContent"]


def write_replay_table(call: CallTool, revision: str) -> str:
    """Submit independently authored fixture outcomes through the actual table parser."""
    target = {"revision": revision, "taskRef": block_ref(IRO)}
    rows = success(call, "prepare_table", **target)["structuredContent"]["rows"]
    assert {row["label"] for row in rows} == set(IRO_REPLAY)
    assert all(set(row) == {"ref", "label"} for row in rows)
    example = success(call, "prepare_table", **target, rowRef=rows[0]["ref"])["structuredContent"]
    assert example["ref"] == rows[0]["ref"] and "impact" in example["outputSchema"]["properties"]
    assert call("prepare_table", **target, rowRef="foreign")["structuredContent"]["code"] == "ROW_UNAVAILABLE"
    proposals = {}
    for row in rows:
        impact, risk = IRO_REPLAY[row["label"]]
        proposals[row["ref"]] = {
            "iro_topic": row["label"], "iro_value_chain": ["公司營運"], "iro_time_horizon": ["中期"],
            "impact": {"iro_desc": impact, "iro_class": ["潛在負面影響"]},
            "risk_opportunity": {"iro_desc": risk, "iro_class": ["風險"]},
        }
    partial = dict(list(proposals.items())[:1])
    assert call("submit_table", **target, rows=partial)["structuredContent"]["code"] == "INVALID_PROPOSAL"
    return success(call, "submit_table", **target, rows=proposals)["structuredContent"]["revision"]


def submit_replay_paragraph(call: CallTool, revision: str, block: str, text: str) -> str:
    """Use the prepared report brief and submit a fixture through the production validator."""
    args = {"revision": revision, "taskRef": block_ref(block)}
    prepared = success(call, "prepare_paragraph", **args)["structuredContent"]
    assert prepared["revision"] == revision and prepared["writingBrief"] and prepared["evidenceAndTask"]
    return success(call, "submit_paragraph", **args, proposal={"variants": [{"content": text}]})["structuredContent"]["revision"]


def review_and_export(call: CallTool, access: dict, project: Path) -> tuple[Path, str]:
    """Complete user review, preserve an edit and verify the delivered Word bytes."""
    report = success(call, "read_report", **access)["_meta"]["report"]
    revision = report["revision"]
    assert call("export_word", **access, revision=revision)["structuredContent"]["code"] == "EXPORT_BLOCKED"
    pending = [item["fingerprint"] for item in report["review"] if item.get("fingerprint")]
    assert len(pending) == 3
    assert call("confirm_evidence", **access, revision=revision, fingerprints=pending[:1])[
        "structuredContent"]["code"] == "CONFIRMATION_EVIDENCE_CHANGED"
    reviewed = success(call, "confirm_evidence", **access, revision=revision, fingerprints=pending)["_meta"]["report"]
    assert reviewed["exportReady"], reviewed["review"]
    change = "工作小組每半年就環境、社會及管治事宜向董事會提交書面匯報。"
    reviewed = success(call, "save_chapter", **access, revision=reviewed["revision"], chapterId="board_statement",
                       edits=[{"blockId": OVERSIGHT, "text": change}])["_meta"]["report"]
    args = {"revision": reviewed["revision"], "taskRef": block_ref(OVERSIGHT)}
    rejected = call("submit_paragraph", **args, proposal={"variants": [{"content": REPLAY_PARAGRAPHS[OVERSIGHT]}]})
    assert rejected["structuredContent"]["code"] == "MANUAL_EDIT_REQUIRES_REVIEW"
    assert call("export_word", **access, revision=revision)["structuredContent"]["code"] == "STALE_REVISION"
    exported = success(call, "export_word", **access, revision=reviewed["revision"])
    result = exported["structuredContent"]
    word_path = project / result["path"]
    content = word_path.read_bytes()
    assert result["fileName"] == word_path.name
    assert b64decode(exported["_meta"]["download"]["resource"]["blob"]) == content
    with ZipFile(word_path) as word:
        body = word.read("word/document.xml")
        assert change.encode() in body and "晉澧精密工業控股有限公司".encode() in body
        assert "關鍵績效指標表".encode() in body and "風險與機遇".encode() in body
        assert b"PAGEREF" in body and b"<w:tbl>" in body
        assert any(entry.startswith("word/media/") for entry in word.namelist())
        assert OVERSIGHT.encode() not in body and OVERSIGHT_DOC.encode() not in body
    status = success(call, "get_report_status")["structuredContent"]
    assert status["stage"] == "delivered" and status["delivery"] == "current"
    assert status["revision"] == reviewed["revision"]
    assert OVERSIGHT_DOC not in str(status) and change not in str(status)
    return word_path, sha256(content).hexdigest()


def test_hkex_report_from_empty_project(tmp_path: Path) -> None:
    """Validate collection, hosted task contracts, review and Word from a blank root."""
    server = WorkbenchServer(tmp_path, ASSETS)

    def call(name: str, **args: Any) -> dict:
        return server.tool_call(name, args)

    access, status = collect_jinli(call, tmp_path)
    assert status["stage"] == "drafting"
    assert status["report"] == {"framework": "HKEX", "language": "zh-Hant", "reportingYear": 2025}
    assert status["evidence"] == {"needsAnswer": 0, "needsConfirmation": 3, "hasConflict": 0}
    assert status["delivery"] == "blocked"
    revision = status["revision"]
    assert call("prepare_paragraph", revision=revision, taskRef=block_ref(COMPANY))[
        "structuredContent"]["code"] == "PREPARE_ASSESSMENT_CONCLUSION_FIRST"
    revision = write_replay_table(call, revision)
    for block, text in REPLAY_PARAGRAPHS.items():
        revision = submit_replay_paragraph(call, revision, block, text)
    word_path, digest = review_and_export(call, access, tmp_path)

    server = WorkbenchServer(tmp_path, ASSETS)
    assert success(call, "get_report_status")["structuredContent"]["delivery"] == "current"
    actual_word = word_path.read_bytes()
    word_path.write_bytes(actual_word + b"changed")
    assert success(call, "get_report_status")["structuredContent"]["delivery"] == "ready"
    word_path.write_bytes(actual_word)
    original = tmp_path / SUPPLIERS_DOC
    changed = Document(original)
    changed.add_paragraph("合成驗收增補，原有段落位置不變。")
    changed.save(original)
    alerted = success(call, "get_report_status")["structuredContent"]
    assert alerted["stage"] == "collecting" and alerted["delivery"] == "blocked"
    mount = success(call, "open_report")["_meta"]
    access = {"reportId": mount["report"]["reportId"], "panelToken": mount["panelToken"]}
    refreshed = success(call, "refresh_sources", **access, revision=alerted["revision"])["_meta"]["report"]
    pending = [item["fingerprint"] for item in refreshed["review"] if item.get("fingerprint")]
    assert len(pending) == 1
    after = success(call, "get_report_status")["structuredContent"]
    board = next(chapter for chapter in after["chapters"] if chapter["ref"] == reference("chapter", "board_statement"))
    assert board["state"] == "edited" and after["delivery"] == "blocked"
    revision = submit_replay_paragraph(call, after["revision"], SUPPLY_RISK, REPLAY_PARAGRAPHS[SUPPLY_RISK])
    confirmed = success(call, "confirm_evidence", **access, revision=revision, fingerprints=pending)["_meta"]["report"]
    assert success(call, "get_report_status")["structuredContent"]["delivery"] == "ready"
    assert sha256(word_path.read_bytes()).hexdigest() == digest
    detached = success(call, "select_report_sources", **access, revision=confirmed["revision"],
                       selectedFiles=[OVERSIGHT_DOC, STRATEGY_DOC])["_meta"]["report"]
    assert any(issue["blockId"] == SUPPLY_RISK and issue["diagnosticCode"] == "chapter_draft_stale"
               for issue in detached["review"])
    assert call("export_word", **access, revision=detached["revision"])["structuredContent"]["code"] == "EXPORT_BLOCKED"
