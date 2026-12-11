<!-- ABOUTME: 独立版交付和宿主适配的待评审事项及已有验收线索。 -->
<!-- ABOUTME: 已生效规则见长期文档。收尾时归并有效决策，评审过程由 Git 历史保留。 -->

# 独立版交付与宿主适配评审

维护者在决定独立版交付范围、后续合同改动和宿主适配顺序时查阅。现行流程见[架构](./architecture.md)，独立版试用见[安装和样例](../README.zh-CN.md#用合成资料试一遍)。

## 独立版待审事项

| 要决定的问题 | 现状与所需证据 |
| --- | --- |
| 正文页的诊断与正式 Word 是否统一绑定已保存版本 | 自动生成的交付物已属于指定运行。正文检查和手动导出仍接收浏览器的报告投影，服务端结合当前状态与图片处理。若改为只按已保存版本装配，先核对受影响的 API 请求、调用方和版本冲突语义。[正文导出入口](../backend/src/sustainability_desk/api/app.py) |
| 是否继续收口阶段命名 | 部分 SQLite 生成表和索引、准备度 schema 定义以及审阅审计包仍沿用旧标识。涉及数据库版本、生成类型或诊断工具时先评估影响。资料 Agent 的旧范围措辞先核实实际请求或回放。[数据库基线](../backend/src/sustainability_desk/persistence/workbench_schema.sql) · [API 合同](../backend/src/sustainability_desk/contract/report_api.py) · [上下文工程](./context-engineering.md) |
| 是否恢复晟原工作簿快捷生成 | 工作簿快捷生成和配方重建仍以省略知识包的旧签名调用。修复前先决定保留哪些工具，再用上交所包生成并经工作台解析读回。现有案例文件和资料准备命令可运行。[填表脚本](../backend/tests/fixtures/local_e2e/shengyuan/fill_workbook.py) · [配方生成器](../backend/tests/fixtures/local_e2e/shengyuan/build_run_fixtures.py) · [验收数据脚本](../scripts/dev/acceptance_data.py) |
| 交付候选是否走通整条独立版旅程 | 用新数据目录和[晉澧合成资料](../backend/tests/fixtures/local_e2e/jinli/README.md)验证安装、建报、填报或上传、生成、修订、关停重开和 Word。记录模型、真实调用覆盖和产物。同一路径用于一到两分钟的演示录制。 |

### 生成文件的版本复盘

创建报告、填写必需资料、生成 Word、修改并保存正文、返回交付页。复盘发现准备状态查询返回前，已有 Word 能下载，页面当时没有说明文件对应哪一版。界面随后以「生成时的文件」标明该运行的交付物，查询返回后再提示更新。

这次复盘记录覆盖一份报告的一次生成和人工修订，新旧状态模型各遍历 13 个状态和 17 条迁移。前端用延迟的准备状态查询验证标注，后端经 API、SQLite worker 与 Word 渲染器核对已有交付和重新导出的正文。多任务并发、进程中断、报告期变化和证据冲突需要分别验收。[交付页规范](../design.md#35-资料工作区与报告正文页的衔接) · [前端回归](../frontend/components/reports/report-generation-page.test.tsx) · [后端回归](../backend/tests/test_report_generation_persistence.py)

## 宿主适配待验证

计划顺序为千问办公、WorkBuddy、DeepSeek Harness、豆包办公。先用[Codex 港交所繁中基线](../plugins/codex/report-editor/README.md#合成验收)重跑本机项目、选件、状态、人工确认、按版本保存、正式 Word 和重开。在目标客户端实测面板、选区回传、另存、表格和原文定位。涉及资料位置、权限、持久化或编辑方式的取舍先评审。记录模型、宿主版本、实际运行链路和观察到的结果。

| 平台 | 首轮接入验证与分发前置条件 |
| --- | --- |
| 千问办公 | 用本机 MCP 和 Skill 试装，核对工作区读写与用户授权。公开扩展先核对开发者资格与审核入口。[连接器](https://www.alibabacloud.com/help/zh/qwenwork/qw-connectors) · [扩展文档](https://docs.qwenwork.cn/features/extensions) |
| WorkBuddy | 比较 MCP + Skill 和 CLI + Skill。本机优先验证 stdio、项目目录和依赖安装。公开分发前核对发布条件。[连接器开发](https://open.workbuddy.cn/docs/connector) |
| DeepSeek Harness | 验证自定义索引的 npm 或 Git 安装，核对项目目录与编辑面板权限。核实宿主 Office 工具的审阅能力，正式 Word 继续用报告渲染器。[插件索引](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/plugin-market.md) · [版本说明](https://github.com/deepseek-ai/deepseek-harness/releases) |
| 豆包办公 | 桌面本机路径先验证扩展 CLI 和 Skill。应用插件分发先核对远程 MCP 要求，并评审托管与资料边界。[开放平台开发文档](https://open.doubao.com/document) · [应用插件审核](https://open.doubao.com/apps-plugin/docs/release/review-guidelines) |

Writfind 使用独立工作区和数据合同。可持续发展报告的宿主路径验收后，再评估安装、选区和审阅交互能否复用。
