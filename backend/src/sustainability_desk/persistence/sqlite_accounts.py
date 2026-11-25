# ABOUTME(en): Owns the standalone SQLite account and entitlement tables and local owner bootstrap.
# ABOUTME(en): Authenticated callers use the persisted account UUID and the existing AccountContext.
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from sustainability_desk.accounts.entitlement_profiles import require_profile
from sustainability_desk.accounts.service import (
    AccountContext,
    AccountEntitlementError,
    AccountNotFoundError,
)
from sustainability_desk.persistence.sqlite_db import SQLiteDatabase

_LOCAL_OWNER_PROFILE_ID = "local_single_user@1"
_ONBOARDING_STEPS = TypeAdapter(list[str])


def initialize_accounts(connection: sqlite3.Connection) -> None:
    """Create the standalone account tables inside the caller's schema transaction."""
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
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS account_entitlement_grants (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
            profile_id TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT CHECK (ends_at > starts_at),
            ended_at TEXT CHECK (ended_at >= starts_at)
        ) STRICT
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS account_entitlement_grants_one_current_idx
        ON account_entitlement_grants (account_id) WHERE ended_at IS NULL
        """
    )


def get_account_context_for_account(
    connection: sqlite3.Connection, account_id: UUID
) -> AccountContext:
    """Resolve the account's current entitlement in the caller's transaction."""
    row = connection.execute(
        """
        SELECT a.organization_name, a.status, a.registered_at, a.last_active_at, a.onboarding_seen,
               g.id AS grant_id, g.profile_id, g.starts_at, g.ends_at
        FROM accounts a
        LEFT JOIN account_entitlement_grants g ON g.account_id = a.id AND g.ended_at IS NULL
        WHERE a.id = ?
        """,
        (str(account_id),),
    ).fetchone()
    if row is None:
        raise AccountNotFoundError(str(account_id))
    if row["grant_id"] is None:
        raise AccountEntitlementError(str(account_id))
    try:
        profile = require_profile(row["profile_id"])
    except ValueError as error:
        raise AccountEntitlementError(str(account_id)) from error
    return AccountContext(
        account_id=account_id,
        email=None,
        organization_name=row["organization_name"],
        status=row["status"],
        registered_at=datetime.fromisoformat(row["registered_at"]),
        last_active_at=datetime.fromisoformat(row["last_active_at"]),
        grant_id=UUID(row["grant_id"]),
        profile_id=row["profile_id"],
        starts_at=datetime.fromisoformat(row["starts_at"]),
        ends_at=datetime.fromisoformat(row["ends_at"]) if row["ends_at"] else None,
        profile=profile,
        onboarding_seen=tuple(_ONBOARDING_STEPS.validate_json(row["onboarding_seen"])),
    )


async def ensure_local_owner(database: SQLiteDatabase) -> AccountContext:
    """On first launch create the local owner and grant together, otherwise reopen them."""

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
            connection.execute(
                """
                INSERT INTO account_entitlement_grants (id, account_id, profile_id, starts_at)
                VALUES (?, ?, ?, ?)
                """,
                (str(uuid4()), str(account_id), _LOCAL_OWNER_PROFILE_ID, timestamp),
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
    """Read the current entitlement of an authenticated local account."""
    return await database.read(lambda connection: get_account_context_for_account(connection, account_id))


async def has_account_permission(
    database: SQLiteDatabase, *, account_id: UUID, permission: str
) -> bool:
    """Read the independent permission required for internal audit bundles."""
    def read(connection: sqlite3.Connection) -> bool:
        return connection.execute(
            "SELECT 1 FROM account_operator_permissions WHERE account_id = ? AND permission = ?",
            (str(account_id), permission),
        ).fetchone() is not None

    return await database.read(read)
