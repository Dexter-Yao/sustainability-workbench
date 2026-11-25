# Codex 正文面板原型

基于 `ef69193` 的晉澧繁中配方和合成资料清单。原型取三个正文视图，沿用 Report 的章节和块标识以及既有渲染计划。供應鏈管理的三段文字根据合成资料手写构造，用作可编辑正文。表格呈现持份者参与样表，行内格式、表格编辑、撤销、Word 保真与 Agent 提议的采纳留到正式接入时验收。

交互沿用仓库 `design.md` §5 的就地编辑和锁定段落语义。点击可编辑段落即可输入，移开焦点结束本次编辑，点击「保存本章」提交草稿。来源按所选段落显示，选区经预览和显式附加进入上下文，导出前按已保存版本展示可确认和仍需处理的事项。保存冲突会保留当前草稿，用户可核对版本差异后决定是否继续保存。

## 本地复跑

在仓库根目录执行以下命令，建议 Node.js 22 与项目锁定的 Python 环境。

```sh
uv run --project backend --locked python plugins/codex/report-editor/fixture.py tmp/codex-report-editor/jinli-editor.json
node plugins/codex/report-editor/serve.mjs tmp/codex-report-editor/jinli-editor.json tmp/codex-report-editor/preview-state.json 4319
```

访问 [本机正文原型](http://localhost:4319) 或 [模拟宿主](http://localhost:4319/host-probe)。两种视图打开即铺满可用空间。宿主支持全屏时，面板自动请求全屏。保存写入指定的合成状态文件，重开后回到最近一次成功保存的章节。

界面支持简体中文、繁體中文和英文。它优先读取宿主的语言偏好，再按顺序匹配浏览器的首选语言。没有可匹配的语言时使用英文。晉澧正文和来源按繁體中文呈现。可在模拟宿主地址附加 `?locale=zh-HK`、`?locale=zh-CN` 或 `?locale=en-US` 模拟宿主返回的语言。

已有 Playwright 和 Chrome 时可运行下列命令。路径可指定为工作区现有 Playwright 安装。测试启动专用端口和临时状态，截图写入 `tmp/codex-report-editor`。

```sh
REPORT_EDITOR_PLAYWRIGHT="$PWD/frontend/node_modules/playwright" node --test plugins/codex/report-editor/browser.test.mjs
uv run python plugins/codex/host-probe/inspect.py tmp/codex-report-editor
```

## 2026-11-25 验收

- 合并后的后台 Chromium 共 8 项通过，覆盖目录和来源、锁定段落及样表、单击编辑、iframe 默认全屏与显式选区回传、嵌入态保存、并发拒写与草稿恢复、批量确认、窄窗口和三语界面。保存拒绝和重新提交以文件内容读回确认。Word 阻断和确认状态使用测试替身。
- 共用基线的合成语料、存储合同与文档路径检查共 49 项通过。语料测试走生产装配并渲染草稿 Word。
- 本机 ChatGPT 桌面版 `26.1117.41037`（构建 `29803`），随包 Codex CLI `0.171.0-alpha.13`。该 CLI 生成的 App Server schema 包含 `mcpServer/resource/read`、`mcpServer/tool/call` 和 `mcpAppUi`，后者有资源 URI 和展示模式。桌面包静态探针在 `390843.ade21fa549.js` 找到全屏和上下文协议，在 `141674.9b708b2989.js` 找到选区处理路径及可用会话输入框约束，在 `911644.eaf037cac0.js` 找到资源和工具调用路径。工具返回 UI 元数据的说明见 [Codex App Server](https://learn.chatgpt.com/docs/app-server)。界面和上下文调用见 [MCP Apps UI 指南](https://developers.openai.com/plugins/build/chatgpt-ui) 和 [插件扩展](https://developers.openai.com/plugins/build/extensions)。
- 当前证据到桌面包实现和浏览器模拟运行为止。真实 Codex 会话仍需在获准安装后验证仓库级插件发现、全屏挂载、`hostCapabilities.updateModelContext`、用户批准后的上下文以及同一报告写入端点。本阶段只在本机使用合成文件与测试替身执行。

## 接入顺序

优先在 Codex 会话内验 `ui://` 资源挂载和选区附加。会话内路径受限时，可请 Dexter 选择是否接受插件启动的本地编辑页。该页的人工编辑可沿用浏览器验证结果。Agent 取选区可评估已有 MCP 工具或内置浏览器站点工具（WebMCP），后者依赖账户、浏览器权限和宿主验收。[OpenAI 站点工具指南](https://learn.chatgpt.com/docs/webmcp)

文件工作区方向提供正式的报告投影、版本和来源指纹校验、章节写入与恢复。模型任务方向提供受控选区任务和确认清单，导出仍由主线批准的诊断与 Word 路径执行。接入时以这些权威边界替换模拟行为。保存冲突处置、批量确认样例和只读表格是本原型的展示决定。
