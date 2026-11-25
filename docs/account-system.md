<!-- ABOUTME: 独立版账户、启动授权、报告归属、生成批次与本地排障。 -->

# 账户与报告访问

## 本机账户与会话

第一次启动在 SQLite 建立本机账户。以后启动同一数据目录时恢复账户 ID 和引导状态。账户投影的邮箱为空，浏览器通过 `GET /api/account` 读取可用操作。

启动器只绑定 IPv4 回环地址，生成两分钟有效、仅可兑换一次的启动授权。浏览器从 URL 片段读取并清除授权码，通过同源 `POST /api/runtime/local-session` 兑换 HttpOnly Cookie 和独立会话证明。受保护请求同时提交 Cookie 和 `X-Workbench-Session-Proof`，证明保存在启动标签页的 `sessionStorage`。API 校验 Host 和写请求的同源 Origin，监听器根据直接连接的地址判定本机来源。DELETE 同一会话路径撤销凭证，重启进程也会使凭证失效。

## 报告访问和生成

应用层核对报告和资料的账户归属。准则、语言和执行范围由报告配置决定。账户暂停时，应用在写入和后台结果提交前按当前状态重新裁决。归档会使待处理任务失效并清理上传原件。SQLite 保留报告状态和审计事件。

`section_regeneration_batches` 每节只接受一个活动批次。再次发起时可以收回过期租约，重复提交已成功的幂等键可复用结果。批次结果、报告状态序号和审计事件在同一事务中提交。整份报告生成由 `worker_runs` 调度。

## 本机排障

生成页交付正式 Word 和审阅 Word。SQLite 中的任务状态、报告事件和版本记录用于排查。接到具体问题时，可以根据报告或任务定位最近一次运行：

1. 在数据目录的 `workbench.sqlite3` 中，从 `worker_runs` 查报告生成的运行 ID 和状态。整节操作查 `section_regeneration_batches`。
2. 默认在数据目录的 `observability` 下按 UTC 日期保存 JSONL。整份报告生成用同一个运行 ID 关联模型事件 `{run_id}.jsonl` 和阶段事件 `{run_id}.stages.jsonl`。如果设置过 `SUSTAINABILITY_DESK_OBSERVABILITY_ROOT`，以配置目录为准。阶段事件用于定位任务停在哪里，模型事件用于核对当次输入、输出和守卫。
3. 有正式交付时，可用 `read_internal_audit_artifact` 按运行 ID 在 SQLite 解析审计包的本机路径和内容指纹。审计包及模型轨迹从本机资料目录读取，生成页只提供用户交付物。轨迹字段合同见 [上下文工程](./context-engineering.md#7-ai-观测评估与反馈)。
