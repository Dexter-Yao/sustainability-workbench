<!-- ABOUTME: 独立版账户、启动授权、报告归属、生成批次与本地排障。 -->

# 账户与报告访问

先按[安装说明](../SETUP.zh-CN.md)启动工作台。维护者需要追查会话、报告归属或生成记录时，可按本页定位实现和本机证据。

## 本机账户与会话

第一次启动在 SQLite 建立本机账户。以后启动同一数据目录时恢复账户 ID、访问状态和首次引导进度。浏览器通过 `GET /api/account` 同时读取这些事实和可用操作。

启动器只绑定 IPv4 回环地址，启动链接两分钟内可兑换一次。浏览器从 URL 片段读取并清除授权码，通过同源 `POST /api/runtime/local-session` 兑换 HttpOnly Cookie 和独立会话证明。受保护请求同时提交 Cookie 和 `X-Workbench-Session-Proof`，证明保存在启动标签页的 `sessionStorage`。API 校验 Host 和写请求的同源 Origin，监听器根据直接连接的地址判定本机来源。DELETE 同一会话路径撤销凭证，进程重启也会使凭证失效。[会话入口](../backend/src/sustainability_desk/api/local_session.py)

## 报告访问和生成

应用层核对报告和资料的账户归属。账户暂停时，应用在写入和后台结果提交前按当前状态重新裁决。归档会使待处理任务失效并清理上传原件。SQLite 保留报告状态和审计事件。[账户操作](../backend/src/sustainability_desk/accounts/service.py) · [报告存储](../backend/src/sustainability_desk/persistence/reports.py)

`section_regeneration_batches` 每节只接受一个活动批次。再次发起时可以收回过期租约，重复提交已成功的幂等键可复用结果。批次结果、报告状态序号和审计事件在同一事务中提交。整份报告和资料任务由 `worker_runs` 调度，租约到期后剩余尝试次数的任务可恢复。[整节批次](../backend/src/sustainability_desk/persistence/section_generations.py) · [本机队列](../backend/src/sustainability_desk/persistence/sqlite_worker_queue.py)

## 本机排障

1. 先查 [SQLite 定义](../backend/src/sustainability_desk/persistence/workbench_schema.sql)，再对[本机数据库](../SETUP.md#find-and-back-up-local-data)做只读调查。从 `worker_runs` 查报告生成的运行 ID 和状态，整节操作查 `section_regeneration_batches`。
2. 默认在数据目录的 `observability` 下按 UTC 日期保存 JSONL。整份报告生成用同一个运行 ID 关联模型事件 `{run_id}.jsonl` 和阶段事件 `{run_id}.stages.jsonl`。如果设置过 `SUSTAINABILITY_DESK_OBSERVABILITY_ROOT`，以配置目录为准。阶段事件用于定位任务停在哪里，模型事件用于核对当次输入、输出和守卫。
3. 排查浏览器异常或手动导出受阻时，从 `report_events` 查[诊断事件](../backend/src/sustainability_desk/persistence/product_telemetry.py)。按 `event_type` 区分页面活动、错误、导出阻断和业务操作。核对自动生成的 Word 和内部审计包时，从[运行记录与交付索引](../backend/src/sustainability_desk/persistence/lightweight_report_generations.py)按运行 ID 定位文件与内容指纹。

[观测字段合同](./context-engineering.md#7-ai-观测评估与反馈) · [Word 交付与版本](./schema-contract.md#word-交付与版本)
