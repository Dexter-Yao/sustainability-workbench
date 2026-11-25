# ABOUTME(en): Authenticates product API requests against the launcher-issued local session.
# ABOUTME(en): Only the persisted account identity reaches business handlers.
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends

from sustainability_desk.api.local_session import CurrentLocalAccount


@dataclass(frozen=True)
class AuthenticatedUser:
    """An account resolved from the current command-line launch session."""

    account_id: UUID


def current_user(account_id: CurrentLocalAccount) -> AuthenticatedUser:
    """Create the authenticated account for a protected API request."""
    return AuthenticatedUser(account_id)


CurrentUser = Annotated[AuthenticatedUser, Depends(current_user)]
