<!-- ABOUTME: 独立版本机安装、启动、数据目录和验证。 -->

# 安装与运行

[English](./SETUP.md)

安装 Node.js 22 和 [uv](https://docs.astral.sh/uv/)。后端使用 Python 3.12，Python 自带的 SQLite 需为 3.38 或更新版本。

```bash
make doctor
uv sync --project backend
npm ci --prefix frontend
make build-frontend
make run
```

启动命令在本机回环地址同时启动页面、API 和后台任务，并用一次性链接打开工作台。浏览器没有自动打开时，请在两分钟内打开终端显示的地址。刷新当前标签页可继续使用。退出工作台、重启进程或使用独立的新标签页时，需要重新从启动器打开。仅在后台启动可用 `make run ARGS="--no-open"`。

## 模型和数据

要分析资料或生成报告时，将 `backend/.env.example` 复制为 `backend/.env`，填写所使用的模型提供方配置。可以先建报和填写内容，再配置模型。

默认数据目录为 `~/.local/share/sustainability-desk`。用绝对路径设置 `SUSTAINABILITY_DESK_DATA_DIR` 可以使用独立的工作区。备份时先停止工作台，再将数据库和对应文件目录一起复制。
数据目录中已有不受支持的数据库时，启动器会保留原文件并退出。可以指定另一个目录新建工作区。

| 数据目录内的路径 | 内容 |
| --- | --- |
| `workbench.sqlite3` | 报告状态、证据决定、任务、修订与审计记录 |
| `objects/` | 上传原件和手动 Word 导出存档 |
| `deliveries/` | 正式稿、审阅版和内部审计包 |
| `observability/` | 本机模型调用和阶段轨迹 |

重启会打开同一本机账户和既有报告。若任务运行中断，租约到期后，仍有尝试次数的任务会重新入队。

## 验证与可选组件

- `make verify` 运行后端测试、前端测试、lint 和构建。持久化测试会创建临时 SQLite 文件。
- 需处理扫描版 PDF 时执行 `uv sync --project backend --extra ocr`。
- LibreOffice 可预先计算 Word 目录页码。没有版式引擎时，Word 或 LibreOffice 在打开文件时解析页码。
- 浏览器验收才需要安装 Playwright 浏览器。见[前端验证说明](./frontend/README.md)。
