<!-- ABOUTME: 独立版从本机 Supabase 切换到 SQLite 的阶段约定、工作树归属与合成验收。 -->
<!-- ABOUTME: 接入完成后，稳定事实分别并入数据契约、账户设计、架构和安装文档。 -->

# 独立版 SQLite 切换

## 已确认范围

独立版保留企业信息、资料、重要性与定量输入、分章生成、正文修订、诊断和 Word 导出。业务仍由[结构化报告合同](./schema-contract.md)解释。SQLite 承接独立版业务状态，原件、交付文件和观测轨迹继续使用本地文件。独立版从仅监听回环的启动入口授权，无需邮箱密码。Codex 插件继续使用自己的文件工作区。

2026 年 11 月 25 日在断网临时容器内从旧卷副本执行只读汇总。报告、账户、认证用户、报告状态、报告修订、资料绑定、报告事件、资料来源、交付记录和任务均为 0。存储对象表仍有 3 条记录。新 SQLite 从空库开始，旧卷与现有文件保留。此次盘点范围为当前项目的本机 Supabase 卷。

## 共用事务与数据边界

`SQLiteDatabase` 提供 `read` 和 `write`。每个操作在同一个线程内打开一个连接、执行同步回调并结束事务。读事务不开新库，写事务先执行 `BEGIN IMMEDIATE`，每个连接启用外键并限制等待写锁的时间。回调返回已物化结果，事务内只进行短期的数据库操作。模型、文件解析和 Word 排版在事务外执行。当前锁定的 Python 实测使用 SQLite 3.50.4，首轮以 SQLite 默认回滚日志实测串行写入。之后有性能需要时再评估 WAL 和运行时版本。[SQLite 事务](https://www.sqlite.org/lang_transaction.html) · [WAL 版本说明](https://www.sqlite.org/wal.html#the_wal_reset_bug)

按现有 `StoredReportStateV4` 存入一份当前状态，`state_seq` 保留单调递增。账户/报告方向提供 SQLite 状态读写原语，预期序号、已校验 V4 和报告标识为写入输入，返回更新后的序号或未匹配。普通保存、整节重写和整份报告的提交都调用该原语。调用方在同一个写事务中检查账户及报告归属、自己的租约或状态约束，并追加自己的事件与修订。[普通保存](../backend/src/sustainability_desk/persistence/reports.py#L368) · [整节提交](../backend/src/sustainability_desk/persistence/section_generations.py#L481) · [整份报告提交](../backend/src/sustainability_desk/persistence/lightweight_report_generations.py#L562)

表按职责分配。账户、权益、报告、当前状态和普通报告事件归账户/报告方向。资料工作区及其证据表、任务、运行修订与生成产物归队列/恢复方向。两组都以规范 UUID 文本保存共享标识，需比较的时间点使用固定微秒精度的 UTC 时间文本，状态和事件 JSON 在类型边界解析。主会话负责最终汇总初始化顺序与应用接线。启动授权使用同一持久化账户标识恢复工作区。无邮箱的本机账户可使用现有账户投影的空邮箱值，权限投影继续来自[账户合同](./account-system.md)。

### 账户与报告候选的接线

启动时在同一个 `SQLiteDatabase.write` 回调中先调用 `sqlite_accounts.initialize_accounts(connection)`，再调用 `sqlite_reports.initialize_reports(connection)`，最后初始化依赖报告的表。`reports` 提供 `(id, account_id)` 唯一键供资料与任务表做归属外键。初始化提交后，启动器调用 `await sqlite_accounts.ensure_local_owner(database)` 获取持久化 `AccountContext`。已有账户的 Grant 缺失、结束或指向未知档位时，照现有权益规则拒绝访问；账户投影的 `email` 为 `null`。[账户持久化](../backend/src/sustainability_desk/persistence/sqlite_accounts.py) · [报告持久化](../backend/src/sustainability_desk/persistence/sqlite_reports.py)

队列在自己的 `SQLiteDatabase.write` 回调中校验账户权益、活跃报告归属和任务租约。可用 `sqlite_accounts.get_account_context_for_account(connection, account_id)` 和 `sqlite_reports.read_lightweight_v4_state(connection, account_id, report_id)` 读取同一事务的事实。随后调用 `sqlite_reports.compare_and_set_report_state(connection, report_id, expected_state_seq, state)`，其中 `state` 是已校验的 `StoredReportStateV4`。返回 `None` 代表报告状态行不存在或序号已变化。成功时回写报告更新时间，返回新序号；调用方用同一连接追加修订、自己的事件和任务终态，任何失败都由外层事务回滚。普通报告事件可用 `sqlite_reports.append_report_event` 写入，事件载荷仅传审计元数据。[队列写入原语](../backend/src/sustainability_desk/persistence/sqlite_reports.py)

`sqlite_reports.archive_report` 在调用方写事务内将报告归档并记审计。正式删除入口接入时，同一事务还需从资料存储读取应清理的原件路径，交由现有入口在事务外清理。[现行报告归档](../backend/src/sustainability_desk/persistence/reports.py#L235) · [现行删除端点](../backend/src/sustainability_desk/api/reports_router.py#L210)

## 待审阅的正式接入

现行工作台在各阶段保留可运行。下列公开接口改动先以隔离应用验证，合并前共同审阅。

- 启动器发出短有效期、只用一次的本机授权码。浏览器从 URL 片段读取后清除，经同源 `POST /api/runtime/local-session` 取得当前进程的 HttpOnly Cookie 和独立随机的会话证明。受保护的读写与同路径 DELETE 退出须同时校验 Cookie 和 `X-Workbench-Session-Proof`。浏览器候选以当前来源的 `sessionStorage` 保存证明，刷新可继续，新建独立标签页需授权。进程重启使旧凭证失效。只允许进程配置的回环 Host，所有浏览器写操作校验确切 Origin。未授权业务请求返回 401。[Cookie 端口边界](https://www.rfc-editor.org/rfc/rfc6265.html#section-8.5) · [OWASP 同源校验](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html#using-standard-headers-to-verify-origin)
- `GET /api/account` 保留现有账户投影。现有 `GET /api/runtime/client-config` 的候选接法保留环境和报告合同版本，移除 Supabase 连接字段。业务 API、生成输入和导出合同沿用现有口径。客户端、脚本和入口随主线切换同时调整。

## 阶段交付与验收

| 方向 | 独占范围 | 本阶段交付 |
| --- | --- | --- |
| SQLite 账户与报告 | 账户/报告 SQLite 持久化、对应表和测试、V4 读写原语 | 临时库建档和重开、账户隔离、并发保存 409 语义、写入与审计同成同败、结构化状态读回 |
| SQLite 队列与恢复 | 资料、生成与整节回写的 SQLite 持久化候选、对应表与测试 | 队列领取和恢复的首个可审查切片，并记录剩余消费方。用真实临时库验证两个 worker 争领、租约过期回收和过期完成拒绝。等账户/报告原语就绪后验证正式产物提交 |
| 本机启动与会话 | 授权与同源浏览器入口、运行命令候选和合成验证 | 独立进程与临时数据目录验证首次打开、退出、失败授权、重开和回环边界。按项目设计和知识库核查现有重开与人工确认流程，阶段内隔离验证公开接口候选 |

三个会话只用各自的临时应用数据目录、未占用端口和合成资料。共用事务文件、旧卷、`api/app.py`、全局安装说明与验证钩子由主会话维护。切换时先合成报告与任务持久化，再接入启动与会话，通过公开入口验证重启恢复和正式 Word。数据库用例应实际运行，SQLite 阶段不以连接失败跳过。模型任务验收使用合成回放。

## 统一基线后的持久化接线

三个隔离候选已合入 `bcca850`。本机入口可通过 `open_sqlite_workbench` 在一个事务中初始化账户、报告、调度及整份报告生成表，再恢复或开户。数据库以 SQLite 应用标识和 schema 版本识别，遇到已有内容的其他数据库直接拒绝。正式启动器提供当前用户独占的数据目录。[数据库启动](../backend/src/sustainability_desk/persistence/sqlite_workbench.py)

整份报告生成可在 SQLite 保存冻结输入，并在同一个事务中校验账户权益、资料快照标识、租约和已有报告序号。成功提交正文、不可变修订、交付引用和审计事件。导出闸仍有阻断时保存正文和修订，交付物留空。读回可核对报告归属、修订和普通交付物，内部审计件仍走单独的受限入口。当前用合成状态及交付元数据验证。[报告提交与读回](../backend/src/sustainability_desk/persistence/sqlite_report_generations.py)

正式前端、API 和 worker 仍走现有启动流程。下一阶段接入正式资料快照就绪条件、请求幂等、生成 worker、实际 Word 文件的存储及下载。接入本机会话时，正式前端的报告读写、下载及退出都需携带会话证明，并以持久化账户恢复工作区。

### SQLite 后台队列切片

`worker_runs` 持有 File Agent、Image Agent、Mapping 和整份报告生成的调度状态。启动时在报告表之后调用 `create_worker_queue_schema`，其复合外键引用 `reports(id, account_id)`。资料输入、检查点、资料集合快照、生成结果和报告正文由各自的领域持久化拥有。调度模块接收同一个 SQLite 写事务的连接，允许入队与领域输入、回收与事件、完成与领域写入分别原子提交。[SQLite 队列实现](../backend/src/sustainability_desk/persistence/sqlite_worker_queue.py)

现有 worker 在排空前与定时轮询中回收过期租约。继续沿用尝试预算，有余量时回到队列，耗尽时留下 `lease_expired_after_max_attempts`。SQLite 领取时签发新令牌，续租与完成均核验当前尝试、报告归属、令牌和到期时刻。完成判定应先于同事务内的领域写入。此处采用 Vault《好 Harness 依靠按需披露与及时纠偏》第 30–40、58–68 行的做法，以持久状态和提交前校验把中断处理留在代码侧，并用独立连接与合成副作用验收。[现有 worker 回收](../backend/src/sustainability_desk/material/agent_worker.py#L168) · [资料队列回收](../backend/src/sustainability_desk/persistence/material_agent_pipeline.py#L1285) · [报告队列回收](../backend/src/sustainability_desk/persistence/lightweight_report_generations.py#L777) · [隔离验收](../backend/tests/test_sqlite_worker_queue.py)

正式接入还需补齐三处。

- File、Image 和 Mapping 的适配器在同一事务内选择并领取，读取各自的类型化输入。完成时复核正式资料状态，并随调度终态落库档案、检查点、采用决定或失败收据。接入时覆盖显式重试、需要人工处理与被替代的状态。[File 领取](../backend/src/sustainability_desk/persistence/material_agent_pipeline.py#L368) · [Image 领取](../backend/src/sustainability_desk/persistence/material_agent_pipeline.py#L660) · [Mapping 领取](../backend/src/sustainability_desk/persistence/material_agent_pipeline.py#L1070)
- 整份报告的适配器在领取的写事务中确认当前快照和必需证据就绪，再传入候选运行 ID。完成时继续验证冻结输入、预期块、诊断守卫和产物合同，在通过租约校验的同一写事务调用 V4 比较并更新原语，并写运行修订、产物元数据及事件。回收返回的耗尽记录可由适配器在原事务追加失败事件。模型和文件渲染在事务外执行。[报告领取](../backend/src/sustainability_desk/persistence/lightweight_report_generations.py#L366) · [报告完成](../backend/src/sustainability_desk/persistence/lightweight_report_generations.py#L562)
- 整节重写继续经请求预留批次。接入时复用其配额、幂等及过期状态，在同一个写事务校验预留与报告归属并调用共用 V4 比较并更新原语，同时提交批次结果和报告事件。[整节预留](../backend/src/sustainability_desk/persistence/section_generations.py#L197) · [整节完成](../backend/src/sustainability_desk/persistence/section_generations.py#L465)
