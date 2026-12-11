<!-- ABOUTME: 独立版本机安装、模型设置和数据目录的中文操作指引。 -->

# 安装与运行

[English](./SETUP.md)

## 安装和启动

先按[安装命令](./SETUP.md#install-and-start)核对环境、获取项目、安装依赖并启动。启动器会打开工作台，浏览器没有自动打开时，使用终端打印的一次性链接。刷新当前标签页可继续使用。会话失效后，用启动器重新打开。仅在后台启动可用 `make run ARGS="--no-open"`。[启动链接与会话](./docs/account-system.md#本机账户与会话)

## 配置模型

建报和填写内容可以先做。处理资料或生成前，从「本机账户 → 模型设置」填写服务商、模型标识、服务地址和 API Key。保存并选择默认配置，待队列中的模型任务结束后重启。配置文件位置、终端设置和默认项优先级见[模型配置说明](./SETUP.md#configure-a-model)。

## 查找和备份数据

重启会恢复同一数据目录中的账户和报告。备份前先停止工作台，再复制整个数据目录。模型配置和另行指定的轨迹目录分别备份。切换工作区、数据库不受支持时的处理和文件位置见[数据目录说明](./SETUP.md#find-and-back-up-local-data)。会话、任务和导出排障见[账户与报告访问](./docs/account-system.md#本机排障)。

[扫描版 PDF 和 Word 目录页码的可选组件](./SETUP.md#optional-tools) · [开发验证](./CONTRIBUTING.md#before-you-submit)
