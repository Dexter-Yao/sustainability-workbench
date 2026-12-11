<!-- ABOUTME: 本仓库的 Agent 规则：文档归属、当前形态、建模原则与硬约束。 -->
<!-- ABOUTME: 面向零前置上下文的接手者——先读本文，再读 docs/architecture.md。 -->

# 项目级规则

## 这是什么

可持续发展（ESG）报告编制工作台，本机单用户形态。用户填企业信息、做议题重要性评分、
填定量指标、答议题问题、传资料，系统**分章节生成正文**，人工逐段修订后导出 Word。

接手项目先读[架构](./docs/architecture.md)，启动工作台见[安装与运行](./SETUP.zh-CN.md)。

## 文档定位

- 本文件只记录本仓专属约束，不重复通用编码规则。
- 根目录 `AGENTS.md` 与 `CLAUDE.md` 必须文本一致；修改后运行 `cmp AGENTS.md CLAUDE.md`。
- 长期技术文档按下表维护。README、语言导读、组件入口和样例说明链接到对应规则或可执行来源。
  不新增目录导航型文档。

| 读者任务 | 去哪里查 |
| --- | --- |
| 接手项目或区分独立版与宿主职责 | [架构](./docs/architecture.md) |
| 找字段、题目、显示条件、保存状态或导出合同的归属 | [数据契约](./docs/schema-contract.md) |
| 修改模型输入、Prompt、守卫或轨迹 | [上下文工程](./docs/context-engineering.md) |
| 新增或修改议题并验收 | [议题构建指南](./docs/topic-construction-guide.md) |
| 排查会话、报告访问、生成批次或交付文件 | [账户与报告访问](./docs/account-system.md) |
| 安装、配置模型或备份本机数据 | [安装说明](./SETUP.md) · [中文指引](./SETUP.zh-CN.md) |
| 查页面交互、布局或视觉令牌 | [设计系统](./design.md) |
| 查 ESG 概念、术语或议题示例 | [用户手册](./docs/handbook/README.md) |

- 过程性 spec 只在评审或实施期间留在工作树。完成后把生效的规则并入对应文档，
  删除阶段文件，由 Git 历史保留原方案、决策和验收证据。
- **真实企业资料一律不入库。** 仓库内的公司资料全部是合成语料（晟原、晉澧两家虚构公司）。

## 当前形态

- **技术标识是 `sustainability_desk`**（Python 包名、`SUSTAINABILITY_DESK_` 环境变量前缀、
  `sustainability_desk.*.vN` 契约串），刻意与品牌无关，任何情况下不从产品名派生。
  用户可见名 **Sustainability Workbench** 收敛在三个出口：
  `frontend/lib/product-name.ts`、`backend/src/sustainability_desk/contract/product_name.py`、
  各知识包 `format_profile.yaml` 的 `footer.provider_name` / `footer.repository_url`。
  再改名只改这三处。
- 建报选项以[报告配置](./backend/data/report_profiles.yaml)为准。港交所两包是同一骨架的两种语言
  （`tests/test_hkex_package_twins.py` 守护）。包内议题、准则条款与版式参数是产品资产，
  不按「待翻译」处理。
  **封存包**（`package.yaml` 的 `sealed: true`）留在仓库并继续受编译审计守护，但建报不可选；
  当前封存 `gri_en`。**它若解封须走 with reference 路线**：编制依据只能说「参考」，
  写成 in accordance 的「依据…编制」即越界合规主张——覆盖正文、界面与审阅稿文案。

## 验证

- 验证命令见[贡献指南](./CONTRIBUTING.md#before-you-submit)。持久化用例使用临时 SQLite，连接或写入失败直接报错。
- 后端 `uv run --project backend ruff check src tests` 不在 verify 内，需单独跑。
  项目未锁定 Ruff 版本或规则集，记录执行结果时带上版本。纳入 CI 前先确定版本和规则集。
- [文档引用检查](./backend/tests/test_doc_reference_integrity.py)检查长期文档的代码引用和本地 Markdown 链接。
  `test_schema_baseline.py` 断言 schema 只有
  一份基线；`design.md` 的 § 编号被代码注释引用，压缩内容不得改编号。
- 合成语料的无头校验：`uv run --project backend pytest tests/test_local_e2e_fixture_corpora.py`
  ——拿内置语料跑通产品自身的输入链路并渲染出 Word，不调用模型。

## 建模原则

以下三条统领实现取舍；下节「硬约束」是它们在具体链路上的展开，冲突时以本节为准。

- **Parse-First**：低结构输入在入口或阶段边界解析成携带业务判断的领域对象，下游直接消费类型
  而非重新解释原始形态。判据：业务分支依据的是字段类型还是字符串子串？后者即未完成解析。
  已达标的范式：`material/intake/parsers.py`、`material/intake/routing.py`、`assets/*_parser.py`。
- **Agent-readable**：模型——既包括产品内的 LLM，也包括正在改本仓库的 coding agent——面对的是
  从权威事实派生的任务视图，不承担底层实现细节、坐标计算或嵌套编码格式。
  已达标的范式：`table_schema.py` 把 rowSpan/占位格/行序完全隔离在模型视野外；
  `prompts.py` 的列规格只露 header 与业务提示，不露列 key 与内部结构。
- **Harness**：确定性转换与验证留在代码侧，模型只做判断、取舍与解释；偏航时靠 trace 停止，
  而不是不断增加局部补丁。判据：新增一条规则时，问它是**这条链路的结构问题**还是**这个议题的
  内容问题**——前者进代码，后者进配置。词面黑名单只用于安全、合规与业务红线。
  已达标的范式：`observability/{registry,stages,stage_trace}.py`——阶段与实现同址声明、
  四条运行期不变量、必经阶段缺失即阻断（产出静默缺失比失败更危险）。

上述「已达标范式」是改动时的参照标准，不是改造对象。

## 本项目硬约束

- Report / Section / Block Schema 是业务真相源；报告正文页的文档投影与块级编辑动作只是受控投影。
  任何填写、生成、编辑、诊断与导出都必须能回写或读取结构化 `Report`，不得把投影或编辑日志当真相源。
- 范围投影（`report_execution_scope`）的**收集侧与报告侧是两套口径，不得混用**：`collects_*`
  决定用户能否填写并落库，`includes_*` 决定该事实是否进入报告装配与交付物。凡按范围裁剪
  「允许写入的集合」时，必须用报告侧口径重建 Report——让只作展示的输入参与装配，会使章节塌缩、
  已生成的块被判成范围外，用户随即卡在自己无法修正的 403 上。
- **校验与失效判定必须区分「用户没做」与「系统变了」，且不得让用户为系统的变化买单。**
  定量输入的指纹和作答口径见[字段合同](./docs/schema-contract.md#field)。
- **提议处理存量数据前，先数出受影响的条数再决定做不做。**
- Word 导出保真是一级风险，必须作为独立合同验证；不得依赖开放式编辑器导出能力。
- LLM 上下文边界必须保持：红字元指令、内部字段、路径、provenance、debug、raw、source refs、
  评分原始结构不得进入 prompt 或最终 Word 正文。
- 用户可见文本边界与 LLM 上下文边界同级：HTTP 错误响应、200 响应里的失败原因字段与界面提示，
  一律只承载稳定 `code` 与代码侧生成的文案；account_id、report_id、对象路径、上游原始响应体、
  SQL 约束名与 profile_id 只进日志和 trace。**异常消息不是用户文案来源**——`detail=str(exc)`
  会把「异常消息」隐式变成用户契约。防护见 `backend/tests/test_api_error_contract.py`。
- 批量 LLM 运行默认低粒度并发；公司/模型、章节、block、表格行应尽可能 fan-out，真实 LLM 并发
  由全局信号量封顶。不完整 trace 不得冒充完整覆盖。
- 用户已明确授权的目标生成按既定流程执行；为调查或复现新增的重复生成、批量调用必须先说明模型、
  预计调用规模、目的与可跳过性并获得确认。
- 用户资料或结构化答案缺失是一种生成分支，不称为 fallback，不作为故障语义处理。
- 前四章、议题章节、附录是不同建模面；不得为了复用而混成单一工作纸或单一 schema 形态。

## 调查与建模纪律

- **归因某次模型输出或阶段停滞，先读对应运行的轨迹。**
  运行 ID、模型和阶段文件的定位步骤见[本机排障](./docs/account-system.md#本机排障)。
- **查库前先读 schema，不凭印象写表名与列名。** 臆测表名最伤：轮询里查询异常退出会被当成
  「尚未结束」——**静默失败会伪装成运行中**，监控脚本必须能区分「条件未满足」与「查询本身出错」。
- 引用具体事实前，当场读取对应真相源；不得凭记忆推断列名、章节归属、条款范围或模板内容。
- 先框定范围再动手；不默认全量、不擅自扩展到未确认议题。
- 先区分业务概念，再命名或合并字段；不得因字段名相似就视为同一数据链路。
- 英文标识应由真实中文名规范派生；避免 generic、new、old、legacy、wrapper、enhanced 等弱语义命名。
- **新写代码的注释与 docstring 用英文；存量中文注释不单独翻译**，随语言的系统性转换一并处理。
  理由：只翻注释会造出「英文注释指着中文标识符和中文 YAML」的三语混合，比现状更难读。
  模块头的 `# ABOUTME(en):` 已中英并列，是外来者定位职责的入口。注意 `backend/src` 里约 1900 行
  中文出现在**代码字符串**而非注释中（守卫模式、错误文案、prompt 正文），改动即改行为。
- 触及 SSOT、公开 API、生成契约、导出契约或数据迁移时，先给出具体改动文本并等待批准。
- 结论必须可追溯到文件路径与必要行号；建模决策必须有明确依据。
- **上交的决策问题必须自带证据链。** 给不出文件路径与行号就说明调查尚未完成，继续查，不得上交。

## 前端技术约束

- 本项目 Next.js 版本存在破坏性变化；修改 `frontend/app` 路由、页面、Next 自身的 API（next/navigation、next/font 等）或 Next 配置前，
  必须读取已安装 Next 包内 dist/docs 下的对应指南（装完依赖后位于 frontend 的 node_modules 里），并遵守弃用提示。
- **视觉改动必须在本机 `localhost` 上看过截图再提交。** 不据裸 DOM 判断版面。
- **界面文案一律走字典**（`frontend/lib/i18n/{zh-Hans,en}.ts`），组件内不写字面量文案。
  `dictionary.test.ts` 守护中英键集对等且英文字典不含汉字。
- **口径类的全局替换，扫描范围必须含 `public/` 且不限文件类型。** 用 `git grep -il` 扫跟踪文件全集。

## 推送前验证

- `hooks/pre-push` 在每次 `git push` 前跑通 `make verify` 全链路，任一段失败即中止推送。
  新 clone 后执行 `make install-hooks` 恢复（等价于 `git config core.hooksPath hooks`）。
- LibreOffice 为可选组件。[推送检查](./scripts/dev/pre-push-verify.sh)报告预计算页码分支能否验证。
  修改 Word 目录时按[导出合同](./docs/schema-contract.md#word-交付与版本)核对域、书签和缓存。
