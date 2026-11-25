# ABOUTME(en): Prepares a local report workspace from trusted user-selected files.
# ABOUTME(en): Setup and citation selection run outside the host model's tool interface.
from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

from sustainability_desk.contract.knowledge_packages import load_knowledge_package
from sustainability_desk.contract.stored_report_state import (
    StoredReportStateV4,
    empty_stored_report_state,
)
from sustainability_desk.plugin_integration.report_session import ReportSession
from sustainability_desk.plugin_workspace.review import BoardEvidenceSelection
from sustainability_desk.plugin_workspace.workspace import (
    ReportWorkspace,
    WorkspaceRevisionConflict,
    WorkspaceSourceChanged,
)


def main(argv: Sequence[str] | None = None) -> None:
    """Initialize a workspace or save chosen evidence locations into its current revision."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    initialize = commands.add_parser(
        "init", help="Create a Hong Kong Traditional Chinese report workspace."
    )
    initialize.add_argument("project", type=Path)
    initialize.add_argument("--state", type=Path, help="Optional trusted StoredReportStateV4 JSON.")
    initialize.add_argument("--report-id", type=UUID, help="The source report ID paired with --state.")
    initialize.add_argument(
        "--source", action="append", default=[],
        help="Original file path relative to project. Repeat to select more.",
    )
    select = commands.add_parser(
        "select-evidence", help="Record chosen paragraph or line numbers and unresolved conflicts."
    )
    select.add_argument("project", type=Path)
    select.add_argument("selection", type=Path)
    sources = commands.add_parser(
        "select-sources", help="Record the complete set of selected originals after a move or change."
    )
    sources.add_argument("project", type=Path)
    choice = sources.add_mutually_exclusive_group(required=True)
    choice.add_argument(
        "--source", action="append",
        help="An original file path relative to the project. List every original to keep.",
    )
    choice.add_argument("--clear", action="store_true", help="Deselect all originals.")
    args = parser.parse_args(argv)

    if args.command == "init" and (args.state is None) != (args.report_id is None):
        parser.error("--state and --report-id must be supplied together")

    try:
        session = ReportSession(args.project)
        if args.command == "init":
            state = (
                StoredReportStateV4.model_validate_json(args.state.read_bytes())
                if args.state is not None
                else empty_stored_report_state()
            )
            session.initialize(
                state,
                package=load_knowledge_package("hkex_zh_hant"),
                selected_paths=args.source,
                report_id=args.report_id,
            )
            print("Report workspace initialized.")
        elif args.command == "select-evidence":
            saved = ReportWorkspace(args.project).open()
            selection = BoardEvidenceSelection.model_validate_json(args.selection.read_bytes())
            session.save_evidence(saved.revision, selection)
            print("Evidence locations saved. Review the citations in the report panel.")
        else:
            saved = ReportWorkspace(args.project).open()
            session.reselect_sources(saved.revision, args.source or ())
            print("Source selection saved. Reload the report panel to review the changes.")
    except FileExistsError:
        parser.exit(1, "The project already contains a saved report. Choose another directory.\n")
    except (WorkspaceSourceChanged, WorkspaceRevisionConflict):
        parser.exit(1, "The report or an original changed. Reopen the workspace and check the files.\n")
    except (OSError, ValueError):
        parser.exit(1, "Check the project directory, report state and selected source locations.\n")


if __name__ == "__main__":
    main()
