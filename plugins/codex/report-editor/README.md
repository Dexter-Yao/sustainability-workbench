# Codex 报告面板

Codex 插件支持从空项目编制港交所繁体中文报告。用户在报告面板选择原件，在对话里补答，在正文面板确认输入、编辑段落、核对证据并导出正式 Word。章节和重要性评估表由 Codex 生成，表格在面板中只读。项目目录保存报告版本、原资料引用、人工确认和 Word 回执。生成使用 Codex 登录，安装需要本机 CPython 3.12。

[宿主与报告的职责](../../../docs/architecture.zh-CN.md#宿主插件) · [Codex 工具工作流](./skills/report-workbench/SKILL.md)

## 从本机工作区打开报告

使用与本机架构相同的 marketplace 运行包和 CPython 3.12。插件从安装目录读取锁定的 Python 依赖、报告代码和知识包。用户的报告与原始资料另选一个目录。

从源码构建时，在仓库根目录用项目锁生成安装包。发布者可以把生成的 marketplace 目录交给试用者。

```sh
export SUSTAINABILITY_WORKBENCH_PYTHON="$(uv python find --no-python-downloads 3.12)"
export SW_CODEX_MARKETPLACE="/absolute/path/to/new-marketplace"
"$SUSTAINABILITY_WORKBENCH_PYTHON" plugins/codex/build_marketplace.py "$SW_CODEX_MARKETPLACE"
```

拿到运行包后，把 `SW_CODEX_MARKETPLACE` 设为解压后的目录。有 CPython 3.12 的机器也可把 `SUSTAINABILITY_WORKBENCH_PYTHON` 设为对应可执行文件的绝对路径。选择一个本机项目目录，把资料放在目录内。目前支持定位 DOCX 正文段落以及 UTF-8 TXT、Markdown 文本行。

```sh
export SUSTAINABILITY_WORKBENCH_PROJECT="/absolute/path/to/report-project"
codex plugin marketplace add "$SW_CODEX_MARKETPLACE"
codex plugin add sustainability-workbench@sustainability-local
```

每个 MCP 实例绑定一个明确选择的报告目录。桌面应用启动时传入项目路径和 Python 解释器。开发验证所用的桌面包内置 Codex CLI 版本为 `0.171.0-alpha.13`。该版本需要在测试配置的 `[features]` 节启用 `enable_mcp_apps = true`。

```sh
open -n --env "SUSTAINABILITY_WORKBENCH_PYTHON=$SUSTAINABILITY_WORKBENCH_PYTHON" \
  --env "SUSTAINABILITY_WORKBENCH_PROJECT=$SUSTAINABILITY_WORKBENCH_PROJECT" \
  -a /Applications/ChatGPT.app
```

在 Codex 会话请插件打开报告。创建报告时可指定原件，之后可在「資料原件」调整。与 Codex 补充企业、报告期间、议题答案、重要性评分和定量指标，在面板核对后保存。请 Codex 按章节起草。点击段落可直接修订，点击「儲存本章」提交。导出前在面板核对原文和位置，确认整批证据，通过检查后把正式 Word 写入项目。支持文件下载的宿主还可另存副本。

Codex 可调用 `get_report_status` 一次读取最新阶段、各章进度、证据待办和交付状态。改动报告、文件或相关证据后，旧 Word 仍可打开，已交付状态会重新核验。对话和面板可随用户切换简体、繁体或英语，正文和 Word 使用建报选定的港交所繁体中文知识包。

## 合成验收

使用[晉澧合成资料和输入配方](../../../backend/tests/fixtures/local_e2e/jinli/README.md)从空项目调用插件。回归覆盖选件、补答确认、评估表和多章段落校验、人工修订、批量证据确认、正式 Word 和再次打开。原件更新后，重核所选资料即可复查受影响的证据，当前交付状态随之重新核验。

在仓库根目录运行 Python 用例。浏览器用例使用[前端目录的 Playwright](../../../frontend/README.md)，需先安装该目录的依赖和 Chromium。

```sh
uv run --project backend --locked pytest -q \
  backend/tests/test_codex_hkex_flow.py backend/tests/test_plugin_report_session.py \
  backend/tests/test_codex_report_plugin_mcp.py
REPORT_EDITOR_PLAYWRIGHT="$PWD/frontend/node_modules/playwright" \
  node --test plugins/codex/report-editor/browser.test.mjs
```

桌面验收包括全屏挂载、编辑、选区回传和另存对话框。界面协议见 [插件界面指南](https://developers.openai.com/plugins/concepts/ui-guidelines#fullscreen) 和 [Codex App Server](https://learn.chatgpt.com/docs/app-server)。
