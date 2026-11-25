<!-- ABOUTME(en): Backend entry point and local verification. -->

# Backend

The local launcher starts the API and durable worker against a single SQLite file. Use the repository's [setup instructions](../SETUP.md) to build and launch the workbench.

```bash
uv run --project backend pytest -q backend/tests
```

Run that command from the repository root. Tests create isolated data directories and use synthetic reports.
