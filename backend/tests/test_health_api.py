# ABOUTME(en): Verifies readiness against the file-backed schema and the worker lifetime.
import asyncio

import httpx

from sqlite_test_support import make_unit_app
from sustainability_desk.persistence.settings import persistence_settings


async def test_live_is_available_before_workbench_startup():
    app = make_unit_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/health/live")).json() == {"status": "ok"}
        assert (await client.get("/api/health/ready")).status_code == 503


async def test_worker_and_local_directories_are_required(database):
    app = make_unit_app()
    app.state.database = database
    stopper = asyncio.Event()
    app.state.worker_task = asyncio.create_task(stopper.wait())
    settings = persistence_settings()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/health/ready")).status_code == 503
            settings.local_storage_root.mkdir(parents=True)
            settings.artifact_root.mkdir(parents=True)
            ready = await client.get("/api/health/ready")
            assert ready.status_code == 200
            assert set(ready.json()["components"].values()) == {"ready"}
            stopper.set()
            await app.state.worker_task
            assert (await client.get("/api/health/ready")).status_code == 503
    finally:
        stopper.set()
        await app.state.worker_task
