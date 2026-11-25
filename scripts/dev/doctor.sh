#!/usr/bin/env bash
# ABOUTME: Local development preflight — checks the local build toolchain.
# ABOUTME: Never reads or prints secrets. Any hard failure exits, so nothing starts against a wrong environment.
# ABOUTME(zh): 本地开发前置检查；输出为英文，与产品界面语言无关——它是给装机者看的工具信息。
set -euo pipefail

required=(node npm uv)
for command_name in "${required[@]}"; do
  command -v "$command_name" >/dev/null || { echo "Missing command: $command_name" >&2; exit 1; }
done

node_major="$(node -p 'process.versions.node.split(".")[0]')"
if (( node_major < 22 )); then
  echo "Node.js 22 or newer is required; found $(node --version)" >&2
  exit 1
fi

# LibreOffice only pre-computes table-of-contents page numbers, so it is an enhancement rather than
# a hard dependency: each entry is a PAGEREF field pointing at a bookmark in the same document and
# carries a dirty flag, which Word and LibreOffice resolve on open (measured identical to the
# pre-computed numbers, entry by entry). The only difference is whether the number is already there
# or is computed as the document opens — not worth demanding a whole 800 MB office suite.
# "Available" means it runs, as page_layout_renderer in backend/src/sustainability_desk/export/toc.py
# defines it: an uninstall can leave a wrapper on PATH that execs a bundle which is gone. doctor runs
# before the backend environment exists, so it probes from the shell instead of calling that function.
layout_engine_runs=false
for engine_name in soffice libreoffice; do
  if engine_path=$(command -v "$engine_name") && "$engine_path" --version >/dev/null 2>&1; then
    layout_engine_runs=true
    break
  fi
done
$layout_engine_runs \
  || echo "Note: LibreOffice is not available (~800 MB). Word TOC page numbers will be resolved by the reader on open; install it if you want them frozen at export time."
# pandoc only regenerates the .docx derivatives of the synthetic corpus; not on the product path.
command -v pandoc >/dev/null 2>&1 \
  || echo "Note: pandoc not found. The .docx derivatives of the synthetic corpus cannot be rebuilt (the product itself is unaffected)."

# Both of the following are install-on-demand; missing them does not break the main flow, but with
# nobody to say so the user hits an unguided failure plus an unannounced large download.
# Probe the PROJECT venv, not the system interpreter: OCR installs into backend/.venv, so checking
# system Python would warn every user forever — a permanently false note is worse than none.
# Skip entirely when the venv does not exist yet; at that point the user has not run uv sync.
if [[ -x "backend/.venv/bin/python" ]]; then
  backend/.venv/bin/python -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('rapidocr') else 1)" >/dev/null 2>&1 \
    || echo "Note: OCR components are not installed (~220 MB). Scanned (image-only) PDFs cannot be read; run 'uv sync --extra ocr' when you need them."
fi
[[ -d "$HOME/Library/Caches/ms-playwright" || -d "$HOME/.cache/ms-playwright" ]] \
  || echo "Note: Playwright browsers are not installed (~540 MB). 'npm run test:e2e' will fail; run 'npx playwright install chromium' when you need it."

if [[ ! -f backend/.env ]]; then
  echo "Note: configure a model in backend/.env before running generation (see SETUP.md)."
fi

echo "Local development preflight passed"
