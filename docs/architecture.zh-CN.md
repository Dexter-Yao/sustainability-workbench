<!-- ABOUTME: 架构中文导读，按维护任务链接到架构章节和实现。 -->

# 架构说明

[English](./architecture.md)

## 主链

企业信息、重要性评估、定量指标和议题答案进入结构化报告。文件先经理解和映射，成为对应块可采用的证据。系统按块起草，人工可核对来源、逐段修订。确定性的导出检查通过后才交付 Word。[报告主链](./architecture.md#the-main-chain)

## 独立版运行时

独立版以本机启动器、SQLite 和后台任务运行。生成页提供当次运行保存的文件，正文页用于修订后重新检查和导出。[独立版架构](./architecture.md#standalone-runtime) · [安装与运行](../SETUP.zh-CN.md)

## 宿主插件

宿主承接工作区、权限、语言和编辑交互，报告规则由共享合同提供。Codex 的报告保存在用户选择的项目目录。[宿主边界](./architecture.md#host-plugins) · [Codex 报告面板](../plugins/codex/report-editor/README.md)

## 知识包

每个包承载一套披露框架和一种报告语言。要查字段、议题、指标或模板的归属，见[数据契约](./schema-contract.md#ssot-路径)。要修改议题和验证交付，见[议题构建指南](./topic-construction-guide.md)。

## 运行时阶段

排查某次运行时，从[本机排障](./account-system.md#本机排障)定位阶段和模型轨迹。改动任务装配、可见证据或守卫时，查看[上下文工程](./context-engineering.md)。
