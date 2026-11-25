<!-- ABOUTME(en): Frontend export and browser acceptance. -->

# Frontend

`npm run build` produces the static site in `out/`. The local launcher serves it and the API from the same origin. See [setup](../SETUP.md) for how to open the workbench.

From this directory, use `npm test` and `npm run lint` for unit checks. Install a Playwright browser with `npx playwright install chromium` to run the production-launcher check:

```bash
node scripts/verify-local-session.mjs
```

The check starts its own loopback server and uses an isolated data directory. It exercises authorization, report creation and recovery, and sign-out in the built application.

Read-only Playwright specs can target an isolated instance using `SUSTAINABILITY_DESK_E2E_BASE_URL`. To enable the authenticated specs, provide the instance's one-time `SUSTAINABILITY_DESK_E2E_LAUNCH_URL`. When testing screenshots with a report, use a dedicated synthetic report.
