# ABOUTME(en): Loopback-only acceptance app for the candidate standalone session route and browser entry.
# ABOUTME(en): Injects a synthetic AccountContext and uses no product storage or model services.
from __future__ import annotations

from argparse import ArgumentParser
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import socket
from typing import AsyncIterator
from uuid import UUID

from fastapi import FastAPI
from starlette.responses import FileResponse, Response
from starlette.staticfiles import StaticFiles
import uvicorn

from sustainability_desk.accounts.entitlement_profiles import require_profile
from sustainability_desk.accounts.local_session import LocalSessions
from sustainability_desk.accounts.service import AccountContext
from sustainability_desk.api.local_session import (
    LOOPBACK_HOST,
    CurrentLocalAccount,
    LoopbackAddress,
    install_local_sessions,
)
from sustainability_desk.contract.api_error import register_error_handlers

LAUNCH_PAGE = "/local-launch"


def create_acceptance_app(
    assets: Path, address: LoopbackAddress, sessions: LocalSessions
) -> FastAPI:
    """Compose the actual session boundary and an isolated account projection."""
    app = FastAPI(openapi_url=None)
    register_error_handlers(app)
    install_local_sessions(app, address=address, sessions=sessions)

    @app.get(LAUNCH_PAGE)
    def launch_page() -> FileResponse:
        return FileResponse(
            assets / "index.html",
            media_type="text/html",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
                ),
            },
        )

    @app.get("/api/account")
    def account(account_id: CurrentLocalAccount) -> dict[str, object]:
        registered_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        profile = require_profile("local_single_user@1")
        context = AccountContext(
            account_id=account_id,
            email=None,
            organization_name=None,
            status="active",
            registered_at=registered_at,
            last_active_at=registered_at,
            grant_id=UUID("a8fc0f70-4001-4b4f-bc30-c6c9b1468729"),
            profile_id="local_single_user@1",
            starts_at=registered_at,
            ends_at=None,
            profile=profile,
        )
        projection = context.api_projection()
        projection["capabilities"] = {**context.capabilities(), "can_review_internal_audit": False}
        return projection

    @app.put("/api/probe/write", status_code=204)
    def write(_account_id: CurrentLocalAccount) -> Response:
        return Response(status_code=204)

    app.mount("/assets", StaticFiles(directory=assets / "assets"))
    return app


def main() -> None:
    """Start one loopback listener and emit its one-time URL to the calling launcher."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--account-id", type=UUID, required=True)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((LOOPBACK_HOST, args.port))
        listener.listen()
        address = LoopbackAddress(listener.getsockname()[1])
        sessions = LocalSessions(args.account_id)
        app = create_acceptance_app(args.assets, address, sessions)

        @asynccontextmanager
        async def issue_launch_url(_app: FastAPI) -> AsyncIterator[None]:
            print(f"{address.origin}{LAUNCH_PAGE}#launch_code={sessions.issue_launch_code()}", flush=True)
            yield

        app.router.lifespan_context = issue_launch_url
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False))
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
