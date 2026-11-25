# ABOUTME(en): Exercises the file workspace with the shared synthetic report and original documents.
# ABOUTME(en): Concurrent processes and injected file failures must preserve the last committed report.
from __future__ import annotations

import multiprocessing
import json
import os
from pathlib import Path
from shutil import copyfile
from typing import Any
from uuid import UUID

import pytest
from local_e2e_fixture import (
    load_local_e2e_fixture_recipe,
    load_local_e2e_selection_manifest,
    synthesize_stored_report_state,
)
from pydantic import ValidationError

from sustainability_desk.contract.knowledge_packages import KnowledgePackage
from sustainability_desk.contract.models import Inline
from sustainability_desk.contract.stored_report_state import (
    StoredGeneratedBlock,
    StoredReportStateV4,
)
from sustainability_desk.plugin_workspace._section_edits import (
    ParagraphEdit,
    SectionEditRejected,
)
from sustainability_desk.plugin_workspace.workspace import (
    ReportWorkspace,
    SectionCommit,
    WorkspaceReport,
    WorkspaceRevisionConflict,
    WorkspaceSourceChanged,
)

_REPO = Path(__file__).resolve().parents[2]
_CORPORA = Path(__file__).resolve().parent / "fixtures" / "local_e2e"
_JINLI = _CORPORA / "jinli"
_REPORT_FILE = Path(".sustainability-workbench/report.json")
_SECTION = "board_statement"
_BLOCK = "board.oversight"


@pytest.fixture(scope="module")
def jinli() -> tuple[StoredReportStateV4, KnowledgePackage]:
    recipe = load_local_e2e_fixture_recipe(_JINLI / "jinli_report_inputs.zh-Hant.yaml")
    return synthesize_stored_report_state(recipe), recipe.knowledge_package


@pytest.fixture
def saved_workspace(
    tmp_path: Path, jinli: tuple[StoredReportStateV4, KnowledgePackage]
) -> WorkspaceReport:
    state, package = jinli
    manifest = load_local_e2e_selection_manifest(_JINLI / "jinli_materials.yaml")
    originals = tmp_path / "資料"
    originals.mkdir()
    for item in manifest.files:
        copyfile(
            _REPO / manifest.corpusRootRelative / item.relativePath,
            originals / item.relativePath,
        )
    workspace = ReportWorkspace(tmp_path)
    result = workspace.initialize_report(
        state,
        package=package,
        selected_paths=[f"資料/{item.relativePath}" for item in manifest.files],
    )
    assert [(source.relative_path, source.sha256) for source in result.sources] == [
        (f"資料/{item.relativePath}", item.expectedSha256) for item in manifest.files
    ]
    return result


def _prose(block_id: str, text: str, *, bold: bool = False) -> ParagraphEdit:
    return ParagraphEdit(
        block_id=block_id,
        content=(Inline(kind="text", text=text, marks=["bold"] if bold else None),),
    )


def _propose(revision: UUID, text: str) -> SectionCommit:
    return SectionCommit(
        base_revision=revision,
        section_key=_SECTION,
        author="editor",
        edits=(_prose(_BLOCK, text, bold=True),),
    )


def test_save_reopen_and_resume_same_report(
    tmp_path: Path, saved_workspace: WorkspaceReport
) -> None:
    workspace = ReportWorkspace(tmp_path)
    assert saved_workspace.last_section_key is None
    assert saved_workspace.report.knowledgePackageId == "hkex_zh_hant"
    assert len(saved_workspace.sources) == 25
    source = saved_workspace.sources[0]
    assert (
        workspace.read_source(saved_workspace.revision, source.relative_path)
        == (tmp_path / source.relative_path).read_bytes()
    )
    (tmp_path / "unselected.txt").write_text("unselected", encoding="utf-8")
    with pytest.raises(ValueError, match="not selected"):
        workspace.read_source(saved_workspace.revision, "unselected.txt")

    generated = workspace.commit_section(
        SectionCommit(
            base_revision=saved_workspace.revision,
            section_key=_SECTION,
            author="agent",
            edits=(_prose(_BLOCK, "董事會監督可持續發展事宜。"),),
        )
    )
    assert generated.edited_block_ids == frozenset()
    edited = workspace.commit_section(
        _propose(generated.revision, "董事會審閱年度可持續發展表現。")
    )
    reopened = ReportWorkspace(tmp_path).open()
    assert reopened == edited
    assert reopened.last_section_key == _SECTION
    assert reopened.edited_block_ids == {_BLOCK}
    assert reopened.report.find_block(_BLOCK).content == [
        Inline(kind="text", text="董事會審閱年度可持續發展表現。", marks=["bold"])
    ]
    assert reopened.state.assessmentInput == saved_workspace.state.assessmentInput
    assert reopened.state.tableBlocks == saved_workspace.state.tableBlocks
    assert (
        reopened.report.find_block("sm.iro_table").table
        == saved_workspace.report.find_block("sm.iro_table").table
    )
    assert reopened.sources == saved_workspace.sources
    assert generated.revision != reopened.revision
    assert os.fsdecode(tmp_path) not in (tmp_path / _REPORT_FILE).read_text(
        encoding="utf-8"
    )
    with pytest.raises(WorkspaceRevisionConflict):
        workspace.commit_section(_propose(generated.revision, "過期提議"))
    assert workspace.open() == reopened


def test_existing_or_unsupported_snapshot_is_never_replaced(
    tmp_path: Path,
    saved_workspace: WorkspaceReport,
    jinli: tuple[StoredReportStateV4, KnowledgePackage],
) -> None:
    workspace = ReportWorkspace(tmp_path)
    state, package = jinli
    snapshot = tmp_path / _REPORT_FILE
    before = snapshot.read_bytes()
    with pytest.raises(FileExistsError):
        workspace.initialize_report(state, package=package)
    assert snapshot.read_bytes() == before

    unsupported = json.loads(before)
    unsupported["format_version"] = 0
    obsolete = json.dumps(unsupported).encode("utf-8")
    snapshot.write_bytes(obsolete)
    with pytest.raises(ValidationError):
        workspace.commit_section(_propose(saved_workspace.revision, "過期格式"))
    assert snapshot.read_bytes() == obsolete


def _race_writer(
    root: Path, base: UUID, author: str, barrier: Any, results: Any
) -> None:
    workspace = ReportWorkspace(root)
    workspace.open()
    commit = SectionCommit.model_validate(
        {
            "base_revision": base,
            "section_key": _SECTION,
            "author": author,
            "edits": [
                {
                    "kind": "paragraph",
                    "block_id": _BLOCK,
                    "content": [{"kind": "text", "text": author}],
                }
            ],
        }
    )
    barrier.wait(timeout=20)
    try:
        workspace.commit_section(commit)
    except WorkspaceRevisionConflict:
        results.put((author, "conflict"))
    else:
        results.put((author, "saved"))


def test_editor_and_agent_processes_cannot_both_commit_the_same_revision(
    tmp_path: Path,
    saved_workspace: WorkspaceReport,
) -> None:
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(3)
    results = ctx.Queue()
    processes = [
        ctx.Process(
            target=_race_writer,
            args=(tmp_path, saved_workspace.revision, author, barrier, results),
        )
        for author in ("editor", "agent")
    ]
    for process in processes:
        process.start()
    try:
        barrier.wait(timeout=20)
        outcomes = dict(results.get(timeout=20) for _ in processes)
        for process in processes:
            process.join(timeout=20)
            assert process.exitcode == 0
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
        results.close()
    assert sorted(outcomes.values()) == ["conflict", "saved"]
    winner = next(author for author, outcome in outcomes.items() if outcome == "saved")
    reopened = ReportWorkspace(tmp_path).open()
    assert reopened.report.find_block(_BLOCK).content == [
        Inline(kind="text", text=winner)
    ]
    assert reopened.last_section_key == _SECTION
    assert reopened.edited_block_ids == ({_BLOCK} if winner == "editor" else set())


@pytest.mark.parametrize("change", ["replace", "remove", "symlink"])
def test_source_change_after_staging_preserves_saved_chapter(
    tmp_path: Path,
    saved_workspace: WorkspaceReport,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    workspace = ReportWorkspace(tmp_path)
    saved = workspace.commit_section(_propose(saved_workspace.revision, "已保存內容"))
    snapshot = tmp_path / _REPORT_FILE
    before = snapshot.read_bytes()
    source = tmp_path / saved.sources[0].relative_path
    fsync = os.fsync

    def sync_and_change(fd: int) -> None:
        fsync(fd)
        if change == "replace":
            replacement = source.with_suffix(".replacement")
            replacement.write_bytes(b"x" * source.stat().st_size)
            replacement.replace(source)
        else:
            source.unlink()
            if change == "symlink":
                source.symlink_to(tmp_path / saved.sources[1].relative_path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", sync_and_change)
        with pytest.raises(WorkspaceSourceChanged):
            workspace.commit_section(_propose(saved.revision, "不能覆寫"))
    assert snapshot.read_bytes() == before
    assert workspace.open() == saved
    with pytest.raises(WorkspaceSourceChanged):
        workspace.read_source(saved.revision, saved.sources[0].relative_path)
    assert not list(snapshot.parent.glob("*.tmp"))


def test_file_publication_failure_preserves_revision_and_can_retry(
    tmp_path: Path,
    saved_workspace: WorkspaceReport,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = ReportWorkspace(tmp_path)
    saved = workspace.commit_section(_propose(saved_workspace.revision, "已保存內容"))
    snapshot = tmp_path / _REPORT_FILE
    before = snapshot.read_bytes()
    commit = _propose(saved.revision, "可重試內容")

    def reject_replace(*args: object, **kwargs: object) -> None:
        raise OSError("injected replace failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", reject_replace)
        with pytest.raises(OSError, match="injected replace failure"):
            workspace.commit_section(commit)
    assert snapshot.read_bytes() == before
    assert workspace.open() == saved
    assert not list(snapshot.parent.glob("*.tmp"))
    repaired = workspace.commit_section(commit)
    assert repaired.revision != saved.revision
    assert workspace.open() == repaired


def test_locked_fixed_unknown_and_other_chapter_edits_are_rejected_atomically(
    tmp_path: Path,
    jinli: tuple[StoredReportStateV4, KnowledgePackage],
) -> None:
    state, package = jinli
    state = state.model_copy(
        update={
            "generatedBlocks": {
                "board.management_approach": StoredGeneratedBlock(state="locked"),
            }
        }
    )
    workspace = ReportWorkspace(tmp_path)
    saved = workspace.initialize_report(state, package=package)
    snapshot = tmp_path / _REPORT_FILE
    before = snapshot.read_bytes()
    fixed = SectionCommit(
        base_revision=saved.revision,
        section_key="about_report",
        author="editor",
        edits=(_prose("about.opening", "固定內容"),),
    )
    invalid = [fixed]
    for block in ("board.management_approach", "company_intro.body", "unknown"):
        invalid.append(
            SectionCommit(
                base_revision=saved.revision,
                section_key=_SECTION,
                author="agent",
                edits=(
                    _prose(_BLOCK, "有效提議也不可部分寫入"),
                    _prose(block, "無效修改"),
                ),
            )
        )
    for commit in invalid:
        with pytest.raises(SectionEditRejected):
            workspace.commit_section(commit)
        assert snapshot.read_bytes() == before
    with pytest.raises(ValidationError):
        ParagraphEdit(
            block_id=_BLOCK, content=(Inline(kind="ref", ref="company_name"),)
        )


@pytest.mark.parametrize(
    "selected",
    [
        "../external.txt",
        "/external.txt",
        "nested/../original.txt",
        "nested//original.txt",
        ".sustainability-workbench/report.json",
        "link.txt",
        "linked/external.txt",
        "pipe",
    ],
)
def test_uncontained_or_non_regular_sources_are_rejected(
    tmp_path: Path,
    jinli: tuple[StoredReportStateV4, KnowledgePackage],
    selected: str,
) -> None:
    root = tmp_path / "selected"
    root.mkdir()
    external = tmp_path / "external.txt"
    external.write_text("outside", encoding="utf-8")
    (root / "link.txt").symlink_to(external)
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    os.mkfifo(root / "pipe")
    state, package = jinli
    with pytest.raises((OSError, ValueError)):
        ReportWorkspace(root).initialize_report(state, package=package, selected_paths=[selected])
    assert not (root / _REPORT_FILE).exists()
    assert external.read_text(encoding="utf-8") == "outside"
