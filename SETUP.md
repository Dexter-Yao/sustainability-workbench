<!-- ABOUTME(en): Install, launch, and verify the standalone local workbench. -->

# Setup

[简体中文](./SETUP.zh-CN.md)

## Install and start

Install Git, Make, Node.js 22 or later, and [uv](https://docs.astral.sh/uv/). The backend uses Python 3.12 or later with SQLite 3.38 or later. Clone the repository if needed.

```bash
git clone https://github.com/Dexter-Yao/sustainability-workbench.git
cd sustainability-workbench
```

Install the locked dependencies, build the frontend and start the launcher from the repository root.

```bash
make doctor
uv sync --project backend --locked
npm ci --prefix frontend
make build-frontend
make run
```

The launcher opens a single-use link for the workbench. If your browser does not open, use the link printed in the terminal. Refresh the same tab to continue your session. For a fresh session, start the workbench again and use its new link. To start without opening a browser, run `make run ARGS="--no-open"`. See [local session checks](./docs/account-system.md#本机账户与会话) for link expiry and authorization.

## Configure a model

You can create a report and fill its inputs before configuring a model. For document processing and drafting, open **Local account → Model settings**, select a provider, and enter the model ID, base URL, and API key. Save the profile, choose a default, and restart after queued and running model tasks finish. The launcher continues using the active settings while model tasks are unfinished.

Profiles live in `~/.config/sustainability-desk/model.json` with owner-only access. For terminal setup, export variables or set them in the ignored `backend/.env` file. The [environment template](./backend/.env.example) lists the options. An explicit `SUSTAINABILITY_DESK_DEFAULT_MODEL_ID` takes precedence over the default selected in the settings screen. See [credential and data handling](./SECURITY.md#handling-of-credentials-and-company-data).

## Find and back up local data

The data directory defaults to `~/.local/share/sustainability-desk`. Set `SUSTAINABILITY_DESK_DATA_DIR` to an absolute path to choose a different workbench. Stop the workbench before copying the entire data directory for a backup. Model profiles and an explicitly configured trace directory live separately.

If the data directory contains an unsupported database, the launcher stops and preserves the original database. Choose a separate directory to start a new workbench.

| Path within the data directory | Contents |
| --- | --- |
| `workbench.sqlite3` | Report state, evidence decisions, scheduled work, revisions and audit records |
| `objects/` | Original uploads and archives of explicit Word exports |
| `deliveries/` | Word deliveries, review documents and internal audit bundles |
| `observability/` | Default location for model and stage traces |

For failed or interrupted tasks, see [local troubleshooting](./docs/account-system.md#本机排障).

## Optional tools

- Use `uv sync --project backend --locked --extra ocr` to process scanned PDFs.
- LibreOffice can precompute Word table-of-contents page numbers. Otherwise, Word resolves page references when the reader opens the file.

For development checks, see [Contributing](./CONTRIBUTING.md#before-you-submit).
