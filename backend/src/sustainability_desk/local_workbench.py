# ABOUTME(en): Starts the standalone workbench on a socket bound to IPv4 loopback.
# ABOUTME(en): Owns the private data directory, local account bootstrap and one-time browser launch.
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
import webbrowser

import uvicorn

from sustainability_desk.accounts.local_session import LocalSessions
from sustainability_desk.api.app import create_local_app
from sustainability_desk.api.local_session import LOOPBACK_HOST, LoopbackAddress
from sustainability_desk.llm.local_settings import LocalModelSettingsStore
from sustainability_desk.material.agent_worker import MaterialAgentWorker
from sustainability_desk.material.intake.storage import MaterialStorageClient
from sustainability_desk.persistence.settings import BACKEND, persistence_settings
from sustainability_desk.persistence.sqlite_workbench import open_sqlite_workbench

logger = logging.getLogger(__name__)
_DEFAULT_FRONTEND = BACKEND.parent / "frontend" / "out"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Start Sustainability Workbench on this computer.")
    parser.add_argument("--port", type=int, default=0, help="Local port. By default the OS selects a free one.")
    parser.add_argument("--no-open", action="store_true", help="Print the one-time browser address.")
    return parser


async def _run(args: argparse.Namespace) -> None:
    if not (_DEFAULT_FRONTEND / "index.html").is_file():
        raise SystemExit("The frontend is missing. Run make build-frontend from the project directory.")
    settings = persistence_settings()
    settings.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    settings.local_storage_root.mkdir(mode=0o700, exist_ok=True)
    settings.artifact_root.mkdir(mode=0o700, exist_ok=True)
    database, owner = await open_sqlite_workbench(settings.database_path)
    model_settings_store = LocalModelSettingsStore.for_launcher()
    catalog = await model_settings_store.activate_for_launch(database)
    catalog.install()
    sessions = LocalSessions(owner.account_id)
    worker = MaterialAgentWorker(database=database, storage=MaterialStorageClient(settings), worker_id=f"workbench-{os.getpid()}")
    with socket.socket() as listener:
        if os.name == "posix":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((LOOPBACK_HOST, args.port))
        listener.listen()
        address = LoopbackAddress(listener.getsockname()[1])
        app = create_local_app(
            database=database, address=address, sessions=sessions,
            frontend_root=_DEFAULT_FRONTEND, worker=worker,
            model_settings_store=model_settings_store,
        )
        launch_url = f"{address.origin}/login#launch_code={sessions.issue_launch_code()}"
        config = uvicorn.Config(app, host=LOOPBACK_HOST, port=address.port, proxy_headers=False, ws="none", access_log=False)
        server = uvicorn.Server(config)
        print(launch_url, flush=True)
        if not args.no_open:
            async def open_browser() -> None:
                # The socket is already bound and listening; the server can now accept the tab.
                try:
                    await asyncio.to_thread(webbrowser.open, launch_url)
                except OSError:
                    logger.warning("Open the address printed in this terminal to launch the workbench.")

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(open_browser())
                await server.serve(sockets=[listener])
        else:
            await server.serve(sockets=[listener])


def main() -> None:
    """Run the local launcher using the configured private workbench."""
    parser = _parser()
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
