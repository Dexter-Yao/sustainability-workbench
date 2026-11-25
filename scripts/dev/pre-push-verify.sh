#!/usr/bin/env bash
# ABOUTME: git pre-push 的验证入口，跑通 make verify 全链路后才允许推送到远程。
# ABOUTME(en): Persistence tests open temporary SQLite files. LibreOffice is optional.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

if [[ -n "${SUSTAINABILITY_DESK_SKIP_PREPUSH:-}" ]]; then
  echo "pre-push: 已由 SUSTAINABILITY_DESK_SKIP_PREPUSH 显式跳过验证" >&2
  exit 0
fi

started_at=$(date +%s)

echo "== 0/3 前置检查 =="

# LibreOffice is optional: without a runnable engine the Word export tests take the reader-resolved
# TOC path and still pass. Say which TOC path went unverified instead of blocking the push.
# page_layout_renderer is the single owner of "available"; a probe that errors means a broken backend
# environment rather than a missing engine, so it fails loudly instead of reading as "not installed".
if ! layout_engine=$(cd backend && uv run --quiet python -c \
  'from sustainability_desk.export.toc import page_layout_renderer; print(page_layout_renderer() or "")'); then
  echo "   ✗ 无法探测版式引擎：backend 环境异常，先修复再推送" >&2
  exit 1
fi
if [[ -n "$layout_engine" ]]; then
  echo "   ✓ LibreOffice 可运行：预计算目录页码的路径会被验证"
else
  echo "   · LibreOffice 不可用：Word 导出用例走「阅读器打开时解析页码」的路径，预计算页码的路径本次未验证"
fi

# --- 验证链路 ---------------------------------------------------------------
# 与 make verify 同一套命令；此处拆开只为逐段显示进度与耗时。
echo "== 1/3 backend pytest =="
(cd backend && uv run pytest -q)

echo "== 2/3 frontend 测试 / lint / 构建 =="
(cd frontend && npm test && npm run lint && npm run build)

echo "== 3/3 完成 =="
echo "验证通过，用时 $(( $(date +%s) - started_at )) 秒，允许推送。"
