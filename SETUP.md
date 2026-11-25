<!-- ABOUTME(en): Install, launch, and verify the standalone local workbench. -->

# Setup

[简体中文](./SETUP.zh-CN.md)

Install Node.js 22 and [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 for the backend. The workbench needs SQLite 3.38 or later, as reported by the Python runtime.

```bash
make doctor
uv sync --project backend
npm ci --prefix frontend
make build-frontend
make run
```

The launcher starts the API, static frontend and worker on an available loopback port. It opens the browser with a single-use link. If the browser does not open, use the address printed by the launcher within two minutes. Refreshing the same tab keeps the session. After signing out, restarting the process, or opening a separate tab, use a new launcher link. To start without focusing a browser, run `make run ARGS="--no-open"`.

## Models and local files

Copy `backend/.env.example` to `backend/.env` and fill in a model provider when you want to analyse evidence or generate text. You can set up a report and fill its fields before configuring a model.

The data directory defaults to `~/.local/share/sustainability-desk`. Set `SUSTAINABILITY_DESK_DATA_DIR` to an absolute path to choose a different workbench. Keep the database and these directories together when backing up a stopped workbench.
If the data directory already contains an unsupported database, the launcher stops before writing to it. Choose a separate directory to start a new workbench.

| Path within the data directory | Contents |
| --- | --- |
| `workbench.sqlite3` | Report state, evidence decisions, scheduled work, revisions and audit records |
| `objects/` | Original uploads and archives of explicit Word exports |
| `deliveries/` | Word deliveries, review documents and internal audit bundles |
| `observability/` | Local model and stage traces |

Restarting reopens the same account and reports. Work interrupted during a lease is available after that lease expires, provided the attempt budget remains.

## Verification and optional tools

- `make verify` runs the Python and TypeScript tests, lint and the frontend build. Persistence tests create temporary SQLite files.
- Use `uv sync --project backend --extra ocr` to process scanned PDFs.
- LibreOffice can precompute Word table-of-contents page numbers. Without it, the reader resolves the page references on open.
- Playwright browsers are only needed for browser acceptance. See [Frontend checks](./frontend/README.md).
