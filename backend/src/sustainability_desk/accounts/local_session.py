# ABOUTME(en): Process-local launch grants and browser sessions for a single persistent account.
# ABOUTME(en): The trusted launcher issues grants; browser code can only exchange or revoke credentials.
from __future__ import annotations

from collections.abc import Callable
from secrets import compare_digest, token_urlsafe
from threading import Lock
from time import monotonic
from uuid import UUID

_LAUNCH_CODE_LIFETIME_SECONDS = 120
_TOKEN_BYTES = 32
_TOKEN_LENGTH = 43


def _matches(candidate: str | None, expected: str | None) -> bool:
    return (
        expected is not None
        and candidate is not None
        and len(candidate) == _TOKEN_LENGTH
        and candidate.isascii()
        and compare_digest(candidate, expected)
    )


class LocalSessions:
    """Hold one pending launch grant and one active browser session in memory."""

    def __init__(self, account_id: UUID, *, clock: Callable[[], float] = monotonic) -> None:
        self._account_id = account_id
        self._clock = clock
        self._lock = Lock()
        self._launch_code: str | None = None
        self._launch_expires_at = 0.0
        self._session_token: str | None = None

    def issue_launch_code(self) -> str:
        """Issue a short-lived code from the trusted launcher, replacing any pending code."""
        with self._lock:
            self._launch_code = token_urlsafe(_TOKEN_BYTES)
            self._launch_expires_at = self._clock() + _LAUNCH_CODE_LIFETIME_SECONDS
            return self._launch_code

    def exchange(self, code: str | None) -> str | None:
        """Atomically consume a valid code and rotate the active session token."""
        with self._lock:
            if self._clock() >= self._launch_expires_at or not _matches(code, self._launch_code):
                return None
            self._launch_code = None
            self._session_token = token_urlsafe(_TOKEN_BYTES)
            return self._session_token

    def account_id_for(self, token: str | None) -> UUID | None:
        """Resolve a current session to the persistent account identifier."""
        with self._lock:
            return self._account_id if _matches(token, self._session_token) else None

    def revoke(self, token: str | None) -> None:
        """Revoke the presented session without affecting a subsequently issued session."""
        with self._lock:
            if _matches(token, self._session_token):
                self._session_token = None
