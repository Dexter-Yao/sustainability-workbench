# ABOUTME(en): Archives explicit Word exports in the private local workbench directory.
# ABOUTME(en): Audit events retain a fingerprint and record whether the file was archived.
from __future__ import annotations

import hashlib
import logging
from uuid import UUID, uuid4

from sustainability_desk.persistence.local_storage_transport import (
    LocalStorageTransport,
    PrivateStorageTransportError,
)
from sustainability_desk.persistence.reports import append_report_event
from sustainability_desk.persistence.settings import PersistenceSettings
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase

EXPORTS_BUCKET = "exports"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
logger = logging.getLogger(__name__)


async def archive_export(
    database: SQLiteDatabase, settings: PersistenceSettings, report_id: UUID, data: bytes
) -> None:
    """Best-effort archive followed by the durable export audit event."""
    digest = hashlib.sha256(data).hexdigest()
    object_path = f"{report_id}/{uuid4()}.docx"
    archived = False
    try:
        await LocalStorageTransport(settings).create(EXPORTS_BUCKET, object_path, data, media_type=DOCX_MIME)
        archived = True
    except PrivateStorageTransportError:
        logger.exception("Explicit Word archive failed for report %s", report_id)
    await database.write(lambda connection: append_report_event(
        connection, report_id, actor="system", event_type="report_exported",
        payload={
            "sha256": digest, "bytes": len(data), "objectPath": object_path if archived else None,
            "archived": archived,
        },
    ))
