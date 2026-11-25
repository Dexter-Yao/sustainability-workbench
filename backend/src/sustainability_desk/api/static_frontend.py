# ABOUTME(en): Serves the prebuilt frontend from the same origin as the standalone API.
# ABOUTME(en): Only the frontend export directory is mounted. Private workbench data stays outside it.
from pathlib import Path

from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope


class _ExportedFrontend(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        if path in {".", ""}:
            path = "index.html"
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or Path(path).suffix:
                raise
            return await super().get_response(f"{path}.html", scope)


def mount_frontend(app: FastAPI, directory: Path) -> None:
    """Mount the Next.js static export as the final route in the application."""
    app.mount("/", _ExportedFrontend(directory=directory), name="workbench-frontend")
