# Security

## Reporting a vulnerability

Email **dexter.yao23@gmail.com** with a description and reproduction steps. Please do not open
a public issue for anything exploitable. Expect a first reply within a week; this is a personal
project, not a staffed product.

## What is in scope

This is a single-user application intended to run on your own machine with a loopback listener and a private SQLite data directory. Relevant classes of issue:

- Authentication or report-scope bypass that lets one account read or write another's data.
- Leakage of user-supplied material into logs, traces, prompts or the exported document beyond
  what the report itself is meant to contain.
- Anything that writes to the database or filesystem outside the paths the feature declares.

## What is not

- Public-network deployments. The standalone launcher binds only to IPv4 loopback.
- Model output quality — wrong or invented report text is a correctness matter, not a security
  one. Report it as a normal issue.

## Handling of credentials and company data

Set model API keys through environment variables or the git-ignored `backend/.env`. The launcher
issues a short-lived browser grant for the local account. Keep API keys, launch links, and real
company materials out of the repository. The corpora under `backend/tests/fixtures/` are synthetic.
The gitleaks configuration (`.gitleaks.toml`) identifies permitted ESG metric identifiers.
