# Security

## Reporting a vulnerability

Email **dexter.yao23@gmail.com** privately with a description and reproduction steps using synthetic data. Expect a first reply within a week.

## What is in scope

The standalone workbench is designed for a single user on a local IPv4 loopback address. Report vulnerabilities in the following boundaries privately.

- Authentication or report-scope bypass that lets one account read or write another's data.
- Leakage of user-supplied material into logs, traces, prompts or the exported document beyond
  what the report itself is meant to contain.
- Anything that writes to the database or filesystem outside the paths the feature declares.

Model output quality belongs in the [ordinary bug-report workflow](./CONTRIBUTING.md).

## Handling of credentials and company data

The workbench stores original documents, report state, Word files, and detailed model traces on the computer running it. When you configure a remote model, task input can include text from those documents and user-entered facts sent to the configured provider. Model traces may contain the full input and output for a task.

Keep API keys, launch links, company materials, and private traces out of the repository. See [model setup and local storage](./SETUP.md#configure-a-model) and the [local session contract](./docs/account-system.md#本机账户与会话).
