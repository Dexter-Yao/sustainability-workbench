# ABOUTME(en): Verifies that explicit exports are archived locally and audited against real SQLite.
from hashlib import sha256

from sqlite_test_support import create_report, read_rows
from sustainability_desk.persistence.export_archive import archive_export
from sustainability_desk.persistence.local_storage_transport import LocalStorageTransport
from sustainability_desk.persistence.settings import PersistenceSettings


async def test_explicit_export_archives_bytes_and_records_audit(database, workbench, tmp_path):
    report = await create_report(database, workbench[1].account_id)
    settings = PersistenceSettings(data_dir=tmp_path / "exports")
    content = b"synthetic export test"
    await archive_export(database, settings, report.id, content)

    events = await read_rows(
        database, 'SELECT payload AS "payload [JSON_TEXT]" FROM report_events WHERE report_id = ? AND event_type = ?',
        report.id, "report_exported",
    )
    exported, = events
    payload = exported["payload"]
    assert payload["archived"] is True
    assert payload["sha256"] == sha256(content).hexdigest()
    assert await LocalStorageTransport(settings).read("exports", payload["objectPath"]) == content


async def test_storage_failure_still_records_export_audit(database, workbench, tmp_path):
    report = await create_report(database, workbench[1].account_id)
    settings = PersistenceSettings(data_dir=tmp_path)
    settings.local_storage_root.write_text("cannot create files beneath this path")
    await archive_export(database, settings, report.id, b"synthetic export test")

    events = await read_rows(
        database, 'SELECT payload AS "payload [JSON_TEXT]" FROM report_events WHERE report_id = ? AND event_type = ?',
        report.id, "report_exported",
    )
    assert events[0]["payload"]["archived"] is False
    assert events[0]["payload"]["objectPath"] is None
