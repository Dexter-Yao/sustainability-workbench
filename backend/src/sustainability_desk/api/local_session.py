# ABOUTME(en): HTTP boundary for the standalone loopback application.
# ABOUTME(en): Install the request guard and runtime router together; the launcher owns the listener.
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sustainability_desk.accounts.local_session import LocalSessions
from sustainability_desk.contract.api_error import ApiErrorDetail, api_error
from sustainability_desk.contract.contract_version import contract_version
from sustainability_desk.contract.report_profiles import (
    DEFAULT_CUSTOMER_REPORT_TYPE,
    default_report_profile_id,
    knowledge_package_for_profile,
)

LOOPBACK_HOST = "127.0.0.1"
LOCAL_SESSION_PATH = "/api/runtime/local-session"
SESSION_PROOF_HEADER = "X-Workbench-Session-Proof"
_SESSION_COOKIE_PATH = "/api"


@dataclass(frozen=True)
class LoopbackAddress:
    """Canonical browser address for a socket already bound to IPv4 loopback."""

    port: int

    def __post_init__(self) -> None:
        if not 1 <= self.port <= 65535:
            raise ValueError("An allocated loopback port is required.")

    @property
    def host(self) -> str:
        """Return the exact accepted Host header."""
        return LOOPBACK_HOST if self.port == 80 else f"{LOOPBACK_HOST}:{self.port}"

    @property
    def origin(self) -> str:
        """Return the exact browser origin."""
        return f"http://{self.host}"

    @property
    def cookie_name(self) -> str:
        """Avoid cookie name collisions between independent listeners on the same host."""
        return f"sustainability_desk_session_{self.port}"


class LocalRequestBoundary:
    """Reject unexpected Host and browser writes without the exact same Origin."""

    def __init__(self, app: ASGIApp, *, address: LoopbackAddress) -> None:
        self._app = app
        self._address = address

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        peer = scope["client"]
        if peer is None or peer[0] != LOOPBACK_HOST:
            await _rejected_request(
                403, "local_peer_invalid", "此工作台仅接受本机连接。"
            )(scope, receive, send)
            return

        headers = Headers(scope=scope)
        if headers.getlist("host") != [self._address.host]:
            await _rejected_request(
                400, "local_host_invalid", "请使用本机启动器提供的地址。"
            )(scope, receive, send)
            return
        origins = headers.getlist("origin")
        if (origins or scope["method"] not in {"GET", "HEAD"}) and origins != [
            self._address.origin
        ]:
            await _rejected_request(
                403, "local_origin_invalid", "请从已打开的本机工作台页面操作。"
            )(scope, receive, send)
            return

        async def send_response(message: Message) -> None:
            if message["type"] == "http.response.start" and scope["path"].startswith("/api/"):
                MutableHeaders(scope=message)["cache-control"] = "no-store"
            await send(message)

        await self._app(scope, receive, send_response)


def _rejected_request(status: int, code: str, message: str) -> JSONResponse:
    detail = ApiErrorDetail(code=code, message=message)
    return JSONResponse(
        {"detail": detail.model_dump(mode="json")},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def _browser_credentials(request: Request, address: LoopbackAddress) -> tuple[str | None, str | None]:
    proofs = request.headers.getlist(SESSION_PROOF_HEADER)
    return request.cookies.get(address.cookie_name), proofs[0] if len(proofs) == 1 else None


def _session_required() -> HTTPException:
    return api_error(
        status_code=401,
        code="local_session_required",
        message="请从本机启动器重新打开工作台。",
    )


def require_local_account(request: Request) -> UUID:
    """Resolve the browser credential pair to an account id."""
    sessions = getattr(request.app.state, "local_sessions", None)
    if sessions is None:
        raise _session_required()
    address: LoopbackAddress = request.app.state.loopback_address
    account_id = sessions.account_id_for(*_browser_credentials(request, address))
    if account_id is None:
        raise _session_required()
    return account_id


CurrentLocalAccount = Annotated[UUID, Depends(require_local_account)]


class _LaunchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    code: str | None = None


class LocalClientConfiguration(BaseModel):
    """Runtime configuration exposed by the SQLite standalone application."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    environment: Literal["local"] = "local"
    report_contract_version: str


local_runtime_router = APIRouter(tags=["local runtime"])


@local_runtime_router.post(LOCAL_SESSION_PATH, status_code=204)
def exchange_launch_code(request: Request, launch: _LaunchRequest | None = None) -> Response:
    """Exchange an unexpired launcher code for a session cookie and proof header."""
    sessions: LocalSessions = request.app.state.local_sessions
    address: LoopbackAddress = request.app.state.loopback_address
    credentials = sessions.exchange(launch.code if launch is not None else None)
    if credentials is None:
        raise api_error(
            status_code=401,
            code="local_launch_invalid",
            message="启动授权无效或已过期。请从本机启动器重新打开工作台。",
        )
    response = Response(status_code=204, headers={SESSION_PROOF_HEADER: credentials.proof})
    # The listener is HTTP loopback. Some Safari versions require HTTPS for Secure cookies.
    response.set_cookie(
        address.cookie_name,
        credentials.token,
        path=_SESSION_COOKIE_PATH,
        httponly=True,
        samesite="strict",
    )
    return response


@local_runtime_router.delete(LOCAL_SESSION_PATH, status_code=204)
def end_local_session(request: Request) -> Response:
    """Revoke the current credential pair and expire its cookie."""
    sessions: LocalSessions = request.app.state.local_sessions
    address: LoopbackAddress = request.app.state.loopback_address
    if not sessions.revoke(*_browser_credentials(request, address)):
        raise _session_required()
    response = Response(status_code=204)
    response.delete_cookie(
        address.cookie_name,
        path=_SESSION_COOKIE_PATH,
        httponly=True,
        samesite="strict",
    )
    return response


@local_runtime_router.get("/api/runtime/client-config", response_model=LocalClientConfiguration)
def local_client_configuration() -> LocalClientConfiguration:
    """Expose only the environment and default report contract version."""
    package = knowledge_package_for_profile(default_report_profile_id(DEFAULT_CUSTOMER_REPORT_TYPE))
    return LocalClientConfiguration(report_contract_version=contract_version(package))


def install_local_sessions(
    app: FastAPI, *, address: LoopbackAddress, sessions: LocalSessions
) -> None:
    """Install the standalone router with its request boundary and session state."""
    app.state.loopback_address = address
    app.state.local_sessions = sessions
    app.add_middleware(LocalRequestBoundary, address=address)
    app.include_router(local_runtime_router)
