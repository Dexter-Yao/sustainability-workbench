# ABOUTME: evergreen 文档的引用完整性检查——文档提到的文件路径与代码标识符必须真实存在。
# ABOUTME: 只覆盖可机器判定的引用；语义自洽与行为断言仍需人工核对，本测试不冒充覆盖了那一层。
"""文档引用完整性。

文档体系里会出现代码中从未存在的实体名（如 `MaterialSourceRevision` /
`ParserArtifact` / `UserAssertionRevision`）、已被删除的测试文件与已改名的标识符。
这类错误**只能靠人读一遍才发现**，于是同一份文档被反复调查、反复发现新问题。

检查相对 Markdown 链接、本地文件路径和代码标识符。行为断言是否符合实现仍需人工核对。

**允许清单只许收缩**：新增豁免意味着文档又写了一个代码里没有的名字，必须在此显式说明理由。
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]

# AGENTS.md mirrors CLAUDE.md. The link check also covers task-specific entry points.
AUDITED_DOCS = sorted(
    str(path.relative_to(ROOT))
    for path in (*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"))
    if path.name != "AGENTS.md"
)
LINK_DOCS = AUDITED_DOCS + sorted(
    str(path.relative_to(ROOT))
    for pattern in (
        "frontend/README.md",
        "backend/data/*/README.md",
        "backend/tests/fixtures/local_e2e/*/README.md",
        "plugins/**/*.md",
    )
    for path in ROOT.glob(pattern)
)
_INLINE_LINK = re.compile(r"\]\(\s*(?:<([^>\n]+)>|([^\s)]+))")

#: 文档惯用的相对根：design.md 的 `lib/x.ts` 指 frontend/lib/x.ts，
#: schema 文档的 `contract/models.py` 指 backend/src/sustainability_desk/contract/models.py。
PATH_PREFIXES = [
    "",
    "frontend/",
    "backend/",
    "backend/src/sustainability_desk/",
    "docs/",
]

#: 代码标识符的搜索范围。
CODE_PATHS = [
    "backend/",
    "frontend/app/",
    "frontend/components/",
    "frontend/lib/",
    "frontend/e2e/",
    "scripts/",
]

#: 文档中出现、但代码里**本就不该存在**的标识符——每条必须写明理由。
#: 只许收缩：要新增，先确认它真的属于以下三类之一，而不是又写错了一个名字。
ABSENT_BY_DESIGN: dict[str, str] = {
    # 明确记录为「Agent 没有这个工具」的能力边界
    "list_files": "单文件 Agent 的工具边界（context-engineering.md §4.1）",
}

#: 文档中出现、但**刻意已删除**的路径——文档正是要记录「它已不存在」这件事。
#: 与 ABSENT_BY_DESIGN 同理，只许收缩。
DELETED_BY_DESIGN: dict[str, str] = {
    "backend/.env": "SETUP.md documents this optional, git-ignored configuration file",
}

#: 形如 `financial/dual`、`succeeded/failed` 的并列枚举会被路径正则误捕，非真实路径。
_NOT_A_PATH = re.compile(
    r"^(?:[a-z_]+/)+[a-z_]+$|"          # 全小写下划线的并列枚举
    r"^FileDossier\.|"                   # 合同版本并列
    r"\.[A-Z][A-Za-z]*$|"                # module.ClassName 形式的符号引用
    r"^word/[a-z]+\.xml$|"               # OOXML 包内部件（docx 内部路径，不是仓库文件）
    r"^frontend/test-results/|^traces/"  # 运行期产物：Playwright 输出目录、内部审计包内路径
)


def _path_exists(candidate: str) -> bool:
    stripped = candidate.rstrip("/")
    if "*" in stripped:
        for prefix in ["", "frontend/", "backend/", "backend/src/sustainability_desk/"]:
            result = subprocess.run(
                ["git", "ls-files", prefix + stripped],
                cwd=ROOT, capture_output=True, text=True,
            )
            if result.stdout.strip():
                return True
        return False
    # 允许省略扩展名（文档常写 `components/ui/Hint`）
    for prefix in PATH_PREFIXES:
        base = ROOT / (prefix + stripped)
        if base.exists():
            return True
        if any(base.with_suffix(suffix).exists() for suffix in (".ts", ".tsx", ".py")):
            return True
    return False


def _identifier_exists(token: str) -> bool:
    result = subprocess.run(
        ["git", "grep", "-l", "-F", "-e", token, "--", *CODE_PATHS],
        cwd=ROOT, capture_output=True, text=True,
    )
    return result.returncode == 0 and bool(result.stdout.strip())


@pytest.mark.parametrize("doc_relative_path", LINK_DOCS)
def test_markdown_links_exist(doc_relative_path: str) -> None:
    """Resolve relative Markdown links from the document that readers open."""
    document = ROOT / doc_relative_path
    missing = set()
    for bracketed, plain in _INLINE_LINK.findall(document.read_text(encoding="utf-8")):
        target = urlsplit(bracketed or plain)
        if not target.scheme and not target.netloc and target.path:
            if not (document.parent / unquote(target.path)).exists():
                missing.add(bracketed or plain)
    assert not missing, f"{doc_relative_path} links to missing files: {sorted(missing)}"


@pytest.mark.parametrize("doc_relative_path", AUDITED_DOCS)
def test_documented_paths_exist(doc_relative_path: str) -> None:
    """文档引用的文件路径必须存在——引用一个已删除的文件比不引用更危险。"""

    text = (ROOT / doc_relative_path).read_text(encoding="utf-8")
    candidates = set(re.findall(r"`((?:[A-Za-z_][\w.-]*/)+[\w./*-]+)`", text))
    missing = sorted(
        candidate
        for candidate in candidates
        if not _NOT_A_PATH.search(candidate)
        and candidate not in DELETED_BY_DESIGN
        and not _path_exists(candidate)
    )
    assert not missing, (
        f"{doc_relative_path} 引用了不存在的路径：{missing}；"
        "确属已删除且文档正在记录该事实时，登记到 DELETED_BY_DESIGN 并写明理由"
    )


@pytest.mark.parametrize("doc_relative_path", AUDITED_DOCS)
def test_documented_identifiers_exist(doc_relative_path: str) -> None:
    """文档提到的类名/函数名/常量必须在代码中存在，或登记在 ABSENT_BY_DESIGN 并写明理由。"""

    text = (ROOT / doc_relative_path).read_text(encoding="utf-8")
    identifiers = {
        token
        for token in re.findall(r"`([A-Za-z_][A-Za-z0-9_]{2,})`", text)
        if re.fullmatch(r"[A-Z][A-Za-z0-9]*[a-z][A-Za-z0-9]*", token)
        or re.fullmatch(r"[a-z_][a-z0-9_]*_[a-z0-9_]+", token)
        or re.fullmatch(r"[A-Z][A-Z0-9_]{3,}", token)
    }
    missing = sorted(
        token
        for token in identifiers
        if token not in ABSENT_BY_DESIGN and not _identifier_exists(token)
    )
    assert not missing, (
        f"{doc_relative_path} 提到代码中不存在的标识符：{missing}；"
        "确属刻意不存在（已删除/未实现/能力边界）时登记到 ABSENT_BY_DESIGN 并写明理由"
    )
