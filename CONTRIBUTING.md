# Contributing

**Report bugs with the bundled [synthetic sample data](./README.md#try-the-sample-data).** Include the steps, the knowledge package, and the model used if generation is involved. Send security reports through [the private reporting channel](./SECURITY.md#reporting-a-vulnerability).

**Open an issue before writing a large feature.** For adapting the workbench to an exchange or language, start with [knowledge packages](./docs/architecture.md#knowledge-packages) and the [topic construction guide](./docs/topic-construction-guide.md). Read the [project rules](./AGENTS.md) for the code and document ownership boundaries.

## Before you submit

- Run `make verify` from the repository root. The [Makefile](./Makefile) runs backend pytest and frontend unit tests, lint and build.
- For backend-only checks, run `uv run --project backend pytest -q backend/tests`. Persistence tests use isolated SQLite databases. See the [project verification rules](./AGENTS.md#验证) for Ruff and synthetic report acceptance.
- Run `make install-hooks` after cloning to install the [pre-push check](./AGENTS.md#推送前验证).
- Use the [frontend verification guide](./frontend/README.md) for launcher and browser coverage, and the [Codex report panel guide](./plugins/codex/report-editor/README.md#合成验收) for plugin coverage.
