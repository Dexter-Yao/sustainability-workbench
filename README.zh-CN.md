# Sustainability Workbench

**在自己的电脑上，用 AI 起草可追溯、可逐段修订的 ESG 报告，并导出 Word。**

[English](./README.md) · [安装与运行](./SETUP.zh-CN.md) · [试用资料](#用合成资料试一遍) · [用户手册](./docs/handbook/README.md)

## AI 能帮你编 ESG 报告吗？

企业 ESG 团队和为客户编报的专业机构，可以在工作台里组织制度、台账和指标，查看还有哪些披露需要补充，并在交付前逐段核对草稿与来源。

![晉澧合成案例的报告正文与内容来源](./docs/images/report-provenance.zh.png)

## 在工作台里完成一份报告

1. **确定范围。** 建报时选择披露准则和报告语言，填写企业与报告期，按适用范围完成重要性评估和定量指标。
2. **准备事实。** 上传现有资料，由工作台解析并标出需留意的内容，也可以走引导问题路径。生成前的检查会指出当前缺项。
3. **起草和复核。** AI 根据适用章节、资料和填写内容起草。点击段落看可用的来源，双击可编辑段落就地修订。
4. **检查并导出。** 交付前查看缺项和需要确认的内容，处理阻断后导出可编辑的 Word。生成完成后的交付页也提供带批注的审阅版。最终披露和鉴证由负责的专业人员完成。

## 目前支持的准则与语言

| 建报时可选 | 披露准则 |
| --- | --- |
| 港交所 · 繁體中文或英文 | 香港联合交易所《环境、社会及管治报告守则》附录 C2，含 D 部分气候相关披露。[港交所规则与指引](https://www.hkex.com.hk/Listing/Sustainability/ESG-Academy/Rules-and-Regulations?sc_lang=en) |
| 沪深北 A 股 · 简体中文 | 使用上交所知识包，企业信息中可选择上交所、深交所或北交所的可持续发展报告指引作为编制依据。[上交所第 14 号指引](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/mainipo/c/c_20250516_10779150.shtml) |

## 运行独立版

按[安装与运行](./SETUP.zh-CN.md)启动工作台、配置模型并找到本机数据目录。使用远程模型时，完成当次任务所需的输入会发往你配置的服务。[凭据和企业资料的处理](./SECURITY.md#handling-of-credentials-and-company-data)

## 用合成资料试一遍

使用[晉澧案例](./backend/tests/fixtures/local_e2e/jinli/README.md)体验港交所繁中报告，或用[晟原案例](./backend/tests/fixtures/local_e2e/shengyuan/README.md)体验沪深北 A 股报告。两个案例都包含虚构企业的填报资料和可上传的 Word 文件。

[架构与知识包](./docs/architecture.zh-CN.md) · [Codex 报告面板](./plugins/codex/report-editor/README.md) · [贡献指南](./CONTRIBUTING.md) · [MIT 许可](./LICENSE)
