# ABOUTME(en): Owns the persisted local account and first-launch bootstrap.
# ABOUTME(en): Authenticated callers use the persisted account UUID and the existing AccountContext.
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from sustainability_desk.accounts.service import (
    AccountContext,
    AccountNotFoundError,
)
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase

_ONBOARDING_STEPS = TypeAdapter(list[str])


def initialize_accounts(connection: sqlite3.Connection) -> None:
    """Create the standalone account table inside the caller's schema transaction."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS accounts (
            id TEXT PRIMARY KEY,
            local_owner INTEGER UNIQUE CHECK (local_owner = 1),
            organization_name TEXT,
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
            registered_at TEXT NOT NULL,
            last_active_at TEXT NOT NULL,
            onboarding_seen TEXT NOT NULL DEFAULT '[]' CHECK (json_type(onboarding_seen) = 'array')
        ) STRICT
        """
    )


def get_account_context_for_account(
    connection: sqlite3.Connection, account_id: UUID
) -> AccountContext:
    """Read the persisted account in the caller's transaction."""
    row = connection.execute(
        """
        SELECT organization_name, status, registered_at, last_active_at, onboarding_seen
        FROM accounts WHERE id = ?
        """,
        (str(account_id),),
    ).fetchone()
    if row is None:
        raise AccountNotFoundError(str(account_id))
    return AccountContext(
        account_id=account_id,
        email=None,
        organization_name=row["organization_name"],
        status=row["status"],
        registered_at=datetime.fromisoformat(row["registered_at"]),
        last_active_at=datetime.fromisoformat(row["last_active_at"]),
        onboarding_seen=tuple(_ONBOARDING_STEPS.validate_json(row["onboarding_seen"])),
    )


async def ensure_local_owner(database: SQLiteDatabase) -> AccountContext:
    """Provision the local owner on first launch and reopen it on subsequent launches."""

    def write(connection: sqlite3.Connection) -> AccountContext:
        now = datetime.now(timezone.utc)
        timestamp = now.isoformat(timespec="microseconds")
        row = connection.execute(
            "SELECT id FROM accounts WHERE local_owner = 1"
        ).fetchone()
        if row is None:
            account_id = uuid4()
            connection.execute(
                "INSERT INTO accounts (id, local_owner, registered_at, last_active_at) VALUES (?, 1, ?, ?)",
                (str(account_id), timestamp, timestamp),
            )
        else:
            account_id = UUID(row["id"])
            connection.execute(
                "UPDATE accounts SET last_active_at = ? WHERE id = ? AND last_active_at < ?",
                (
                    timestamp,
                    str(account_id),
                    (now - timedelta(days=1)).isoformat(timespec="microseconds"),
                ),
            )
        return get_account_context_for_account(connection, account_id)

    return await database.write(write)


async def set_onboarding_seen(
    database: SQLiteDatabase, account_id: UUID, steps: list[str]
) -> list[str]:
    """Replace a resolved account's onboarding steps from the validated account request."""
    seen = sorted(set(steps))

    def write(connection: sqlite3.Connection) -> None:
        get_account_context_for_account(connection, account_id)
        connection.execute(
            "UPDATE accounts SET onboarding_seen = ? WHERE id = ?",
            (json.dumps(seen, ensure_ascii=False), str(account_id)),
        )

    await database.write(write)
    return seen


async def read_account_context(database: SQLiteDatabase, account_id: UUID) -> AccountContext:
    """Read the persisted local account identity and status."""
    return await database.read(lambda connection: get_account_context_for_account(connection, account_id))
