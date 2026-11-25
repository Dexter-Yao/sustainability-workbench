# Codex 报告面板

Codex 插件把已选定的本机报告目录、正文编辑器、章节生成和正式 Word 导出连在一起。当前接通港交所繁體中文报告的董事会声明。其它章节可以从同一份报告查看或修订现有段落。表格目前只读。项目目录保存报告版本、原资料引用和人工确认。生成任务由 Codex 会话执行，面板和 Word 导出不需要额外的模型 API 密钥或常驻服务。

## 从本机工作区打开报告

使用与本机架构相同的 marketplace 运行包和 CPython 3.12。插件从安装目录读取锁定的 Python 依赖、报告代码和知识包。用户的报告与原始资料另选一个目录。

从源码构建时，在仓库根目录用项目锁生成安装包。发布者可以把生成的 marketplace 目录交给试用者。

```sh
export SUSTAINABILITY_WORKBENCH_PYTHON="$(uv python find --no-python-downloads 3.12)"
export SW_CODEX_MARKETPLACE="/absolute/path/to/new-marketplace"
"$SUSTAINABILITY_WORKBENCH_PYTHON" plugins/codex/build_marketplace.py "$SW_CODEX_MARKETPLACE"
```

拿到运行包后，把 `SW_CODEX_MARKETPLACE` 设为解压后的目录。有 CPython 3.12 的机器也可把 `SUSTAINABILITY_WORKBENCH_PYTHON` 设为对应可执行文件的绝对路径。初始化只接受相对于报告目录的已选文件。目前支持定位 DOCX 正文段落和 UTF-8 文本行。

```sh
export SUSTAINABILITY_WORKBENCH_PROJECT="/absolute/path/to/report-project"
/bin/sh "$SW_CODEX_MARKETPLACE/report-editor/run-mcp.sh" init \
  "$SUSTAINABILITY_WORKBENCH_PROJECT" --source "board-notes.docx"
codex plugin marketplace add "$SW_CODEX_MARKETPLACE"
codex plugin add sustainability-workbench@sustainability-local
```

初始化会建立空报告。若已有准备好的 V4 报告输入，可在初始化时用 `--state` 和 `--report-id` 同时传入可信的状态文件和对应的报告标识。合成验收请改用下节的完整配方。首轮原型的本机草稿需要重建。

每个 MCP 实例绑定一个明确选择的报告目录。桌面应用启动时传入项目路径和 Python 解释器。开发验证所用的桌面包内置 Codex CLI 版本为 `0.171.0-alpha.13`。该版本需要在测试配置的 `[features]` 节启用 `enable_mcp_apps = true`。

```sh
open -n --env "SUSTAINABILITY_WORKBENCH_PYTHON=$SUSTAINABILITY_WORKBENCH_PYTHON" \
  --env "SUSTAINABILITY_WORKBENCH_PROJECT=$SUSTAINABILITY_WORKBENCH_PROJECT" \
  -a /Applications/ChatGPT.app
```

在 Codex 会话请插件打开报告或起草董事会声明。模型先读取已选原资料的必要片段，再用知识包任务准备并保存段落。点击段落可直接修订，点击「保存本章」提交。来源审阅显示原文和位置。确认一批证据后，如报告已通过正式检查，面板可以将 Word 写入项目目录。支持文件下载的宿主还可另存副本。重新打开报告会读到上次保存的版本。

## 合成验收

将项目变量设为专用的空目录。以下命令使用仓库的晉澧繁中合成配方准备一份带其余报告输入的报告，供董事会声明和最终 Word 流程测试。

```sh
PYTHONPATH="$PWD/backend/tests" uv run --project backend --locked python - "$SUSTAINABILITY_WORKBENCH_PROJECT" <<'PY'
from pathlib import Path
import sys
from plugin_acceptance import seed_jinli_plugin_workspace

seed_jinli_plugin_workspace(Path(sys.argv[1]))
PY
```

打开报告后起草董事会声明的三个段落，手动改一段并保存。确认前尝试正式导出，应显示阻断。集中核对两项文件证据后确认，再导出并打开 Word。核对人工修改、表格与目录。原资料内容变更后，刷新资料可重新审阅受影响的确认。原件移走或更换路径时，使用 `select-sources` 重新指定完整的资料清单，再在面板重开报告。新文件要重新定位证据。

```sh
/bin/sh "$SW_CODEX_MARKETPLACE/report-editor/run-mcp.sh" select-sources \
  "$SUSTAINABILITY_WORKBENCH_PROJECT" --source "retained-notes.docx" --source "replacement.docx"
```

```sh
uv run --project backend --locked pytest -q \
  backend/tests/test_plugin_report_session.py backend/tests/test_codex_report_plugin_mcp.py
REPORT_EDITOR_PLAYWRIGHT="$PWD/frontend/node_modules/playwright" \
  node --test plugins/codex/report-editor/browser.test.mjs
```

在 macOS arm64 的干净 Codex 配置中，随桌面安装的 App Server 已从 marketplace 安装缓存加载运行包和面板资源。空报告通过打开与导出阻断检查。预填的晉澧合成报告用三段生成回放验证了人工修改、批量证据确认、旧版本阻断与正式 Word 回读，保留表格、图表和目录页码域。

此前的实际 Codex 会话生成并保存过一段董事会声明。真实桌面窗口的全屏挂载、选区回传和另存对话框仍需人工验收。界面协议见 [插件界面指南](https://developers.openai.com/plugins/concepts/ui-guidelines#fullscreen) 和 [Codex App Server](https://learn.chatgpt.com/docs/app-server)。
