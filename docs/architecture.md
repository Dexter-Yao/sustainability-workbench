<!-- ABOUTME(en): Report workflow and ownership boundaries for maintainers and host integrators. -->

# Architecture

[简体中文](./architecture.zh-CN.md)

## The main chain

```text
Structured report inputs ────────────────────────────┐
Selected files → File Agent → dossiers → Mapping Agent ┤
                                                     ↓
                                    Block-specific evidence and drafting
                                                     ↓
                                  Structured report → human revision
                                                     ↓
                                   Deterministic checks → Word export
```

The compiled knowledge package defines the report structure, applicability, and which inputs are due at each stage. Within the standalone flow, the File Agent extracts traceable material and the Mapping Agent selects evidence for eligible blocks. The drafting path receives the selected facts through a task-specific context. Reviewers can inspect sources and revise the structured report. See [data and evidence ownership](./schema-contract.md) and the [generation context contract](./context-engineering.md).

The export gate runs deterministic diagnostics against the report being exported. Blocking issues prevent Word delivery. The [diagnostics](../backend/src/sustainability_desk/diagnostics.py) and the [Word renderer](../backend/src/sustainability_desk/export/docx_renderer.py) own these checks and the output layout.

## Standalone runtime

The loopback launcher serves the browser UI and API and runs a background worker. SQLite owns saved report state, revisions and task leases. Files and traces live on disk. The generation page serves the Word files saved for a specific run. The report editor can check and export the report again after revisions. See [setup and storage](../SETUP.md), [account and task troubleshooting](./account-system.md), and [delivery page behavior](../design.md#35-资料工作区与报告正文页的衔接).

## Host plugins

A host adapter owns installation, workspace selection, user and file permissions, interaction language, model tool calls and the editing surface. It uses the shared report, knowledge package, task and export rules. The knowledge package controls the language of the report. Host status is a projection of saved inputs, chapter progress, evidence and the current delivery receipt.

Codex is the implemented host path. A project folder holds its saved report and selected source references. Chapter writes check the saved revision, evidence review is tied to the inputs being confirmed, and the formal Word receipt resolves against that saved revision and its sources. See the [Codex report panel guide](../plugins/codex/report-editor/README.md), [file workspace](../backend/src/sustainability_desk/plugin_workspace/workspace.py), and [status projection](../backend/src/sustainability_desk/plugin_integration/report_status.py).

## Knowledge packages

Each knowledge package holds one disclosure framework and one report language. It supplies the report and topic structure, materiality rules, disclosure requirements, metric catalog, prompt profile and Word layout. The [report profiles](../backend/data/report_profiles.yaml) define what can be selected when creating a report. See [source ownership](./schema-contract.md#ssot-路径) to locate a specific rule and the [topic construction guide](./topic-construction-guide.md) to add or revise a topic.

## Runtime stages

Stage IDs are declared alongside their implementations and collected by the [observability registry](../backend/src/sustainability_desk/observability/registry.py). For an interrupted run, use its stage trace to find the last completed stage. Read the paired model trace to investigate the actual inputs, outputs and guards. See [how to locate a run](./account-system.md#本机排障) and the [trace contract](./context-engineering.md#7-ai-观测评估与反馈).
