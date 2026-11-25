# ABOUTME(en): Resolves the initialized local database from the ASGI application.
# ABOUTME(en): Requests never create or choose the workbench database.
from fastapi import HTTPException, Request

from sustainability_desk.persistence.sqlite_db import SQLiteDatabase


def get_database(request: Request) -> SQLiteDatabase:
    """Return the workbench database installed at application startup."""
    database = getattr(request.app.state, "database", None)
    if database is None:
        raise HTTPException(status_code=503, detail="本机工作台数据尚未就绪")
    return database
