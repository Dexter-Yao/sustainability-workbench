# ABOUTME(en): Verify the standalone launch grant, request boundary and guarded account projection.
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from fastapi.testclient import TestClient
import pytest

from sustainability_desk.api.app import create_local_app
from sustainability_desk.material.agent_worker import MaterialAgentWorker
from sustainability_desk.material.intake.storage import MaterialStorageClient
from sustainability_desk.persistence.settings import persistence_settings
from sustainability_desk.accounts.local_session import LocalSessions
from sustainability_desk.api.local_session import (
    LOCAL_SESSION_PATH,
    LOOPBACK_HOST,
    SESSION_PROOF_HEADER,
    LoopbackAddress,
)

OWNER_ID = UUID("3ca029cd-b57f-4a61-80eb-32ff3e1ce9ad")
ADDRESS = LoopbackAddress(9156)


@pytest.fixture
def local_app(workbench) -> tuple[TestClient, LocalSessions, UUID]:
    database, owner = workbench
    sessions = LocalSessions(owner.account_id)
    worker = MaterialAgentWorker(
        database=database, storage=MaterialStorageClient(persistence_settings()), worker_id="test",
    )
    app = create_local_app(database=database, address=ADDRESS, sessions=sessions, frontend_root=None, worker=worker)
    return TestClient(app, base_url=ADDRESS.origin, client=(LOOPBACK_HOST, 50000)), sessions, owner.account_id


def test_launch_grant_expires_at_its_deadline() -> None:
    clock = [0.0]
    sessions = LocalSessions(OWNER_ID, clock=lambda: clock[0])
    code = sessions.issue_launch_code()
    clock[0] = 120.0
    assert sessions.exchange(code) is None
    replacement = sessions.issue_launch_code()
    clock[0] = 239.999
    credentials = sessions.exchange(replacement)
    assert credentials is not None
    assert sessions.account_id_for(credentials.token, credentials.proof) == OWNER_ID


def test_concurrent_replay_creates_one_session() -> None:
    sessions = LocalSessions(OWNER_ID)
    code = sessions.issue_launch_code()
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(sessions.exchange, [code] * 16))
    credentials, = [result for result in results if result is not None]
    assert sessions.account_id_for(credentials.token, credentials.proof) == OWNER_ID


def test_new_launch_rotates_both_credentials_and_revocation_requires_both() -> None:
    sessions = LocalSessions(OWNER_ID)
    old_grant = sessions.issue_launch_code()
    new_grant = sessions.issue_launch_code()
    assert sessions.exchange(old_grant) is None
    first = sessions.exchange(new_grant)
    second = sessions.exchange(sessions.issue_launch_code())
    assert first is not None and second is not None
    assert first.token != second.token
    assert first.proof != second.proof
    assert sessions.account_id_for(first.token, first.proof) is None
    assert sessions.account_id_for(first.token, second.proof) is None
    assert sessions.account_id_for(second.token, first.proof) is None
    assert not sessions.revoke(second.token, first.proof)
    assert sessions.account_id_for(second.token, second.proof) == OWNER_ID
    assert sessions.revoke(second.token, second.proof)
    assert sessions.account_id_for(second.token, second.proof) is None


def test_process_restart_invalidates_both_credentials() -> None:
    sessions = LocalSessions(OWNER_ID)
    credentials = sessions.exchange(sessions.issue_launch_code())
    assert credentials is not None
    reopened = LocalSessions(OWNER_ID)
    assert reopened.account_id_for(credentials.token, credentials.proof) is None


@pytest.mark.parametrize(
    "value",
    [None, {}, {"code": ""}, {"code": "x" * 43}, {"code": "é" * 43}],
)
def test_missing_and_invalid_codes_never_mint_a_cookie(local_app, value) -> None:
    client, sessions, owner_id = local_app
    code = sessions.issue_launch_code()
    wrong = client.post(LOCAL_SESSION_PATH, headers={"Origin": ADDRESS.origin}, json=value)
    assert wrong.status_code == 401
    assert wrong.json()["detail"]["code"] == "local_launch_invalid"
    assert "set-cookie" not in wrong.headers
    assert SESSION_PROOF_HEADER not in wrong.headers
    assert sessions.exchange(code) is not None


@pytest.mark.parametrize(
    ("headers", "status", "code"),
    [
        ({"Host": "localhost:9156", "Origin": ADDRESS.origin}, 400, "local_host_invalid"),
        ({"Host": "127.0.0.1:9157", "Origin": ADDRESS.origin}, 400, "local_host_invalid"),
        ({"Origin": "http://127.0.0.1:9157"}, 403, "local_origin_invalid"),
        ({"Origin": "http://127.0.0.1:9156.example.invalid"}, 403, "local_origin_invalid"),
        ({"Origin": "null"}, 403, "local_origin_invalid"),
        ({"X-Forwarded-Host": ADDRESS.host, "X-Forwarded-Proto": "http"}, 403, "local_origin_invalid"),
        ([("Origin", ADDRESS.origin), ("Origin", ADDRESS.origin)], 403, "local_origin_invalid"),
    ],
)
def test_host_and_origin_are_checked_before_exchange(local_app, headers, status, code) -> None:
    client, sessions, owner_id = local_app
    launch_code = sessions.issue_launch_code()
    response = client.post(LOCAL_SESSION_PATH, json={"code": launch_code}, headers=headers)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert sessions.exchange(launch_code) is not None


def test_configuration_and_protected_routes(local_app) -> None:
    client, sessions, owner_id = local_app
    config = client.get("/api/runtime/client-config")
    assert config.status_code == 200
    assert set(config.json()) == {"environment", "report_contract_version"}
    assert config.json()["environment"] == "local"
    assert config.json()["report_contract_version"]
    missing = client.get("/api/account")
    assert missing.status_code == 401
    assert missing.json()["detail"]["code"] == "local_session_required"
    code = sessions.issue_launch_code()
    headers = {"Origin": ADDRESS.origin}
    exchange = client.post(LOCAL_SESSION_PATH, headers=headers, json={"code": code})
    assert exchange.status_code == 204
    assert set(exchange.headers["set-cookie"].split("; ")[1:]) == {
        "HttpOnly", "Path=/api", "SameSite=strict"
    }
    assert exchange.headers["cache-control"] == "no-store"
    token = exchange.cookies[ADDRESS.cookie_name]
    proof = exchange.headers[SESSION_PROOF_HEADER]
    assert len(proof) == 43
    assert proof != token
    client.cookies.clear()
    cookie = {"Cookie": f"{ADDRESS.cookie_name}={token}"}
    credentials = cookie | {SESSION_PROOF_HEADER: proof}
    assert client.get("/api/account", headers=cookie).status_code == 401
    assert client.get("/api/account", headers={SESSION_PROOF_HEADER: proof}).status_code == 401
    account = client.get("/api/account", headers=credentials)
    assert account.status_code == 200
    assert account.json()["account"]["id"] == str(owner_id)
    assert account.json()["account"]["email"] is None
    assert account.json()["entitlement"]["profile_id"] == "local_single_user@1"
    assert account.json()["capabilities"]["can_create_report"] is True
    assert client.put("/api/account/onboarding-seen", headers=credentials).status_code == 403
    assert client.put("/api/account/onboarding-seen", headers=cookie | headers).status_code == 401
    assert client.put("/api/account/onboarding-seen", headers=credentials | headers, json={"steps": ["proof"]}).status_code == 200
    replay = client.post(LOCAL_SESSION_PATH, headers=headers, json={"code": code})
    assert replay.status_code == 401
    assert SESSION_PROOF_HEADER not in replay.headers
    foreign_logout = client.delete(LOCAL_SESSION_PATH, headers=credentials | {"Origin": "null"})
    assert foreign_logout.status_code == 403
    assert client.delete(LOCAL_SESSION_PATH, headers=credentials | headers).status_code == 204
    assert client.get("/api/account", headers=credentials).status_code == 401


def test_invalid_or_duplicate_proof_cannot_read_or_logout(local_app) -> None:
    client, sessions, owner_id = local_app
    origin = {"Origin": ADDRESS.origin}
    exchange = client.post(
        LOCAL_SESSION_PATH, headers=origin, json={"code": sessions.issue_launch_code()}
    )
    assert exchange.status_code == 204
    proof = exchange.headers[SESSION_PROOF_HEADER]
    wrong_proof = ("a" if proof[0] != "a" else "b") + proof[1:]
    invalid_headers = [
        [],
        [(SESSION_PROOF_HEADER, wrong_proof)],
        [(SESSION_PROOF_HEADER, proof), (SESSION_PROOF_HEADER, proof)],
    ]
    for invalid in invalid_headers:
        read = client.get("/api/account", headers=invalid)
        logout = client.delete(LOCAL_SESSION_PATH, headers=[*origin.items(), *invalid])
        for response in (read, logout):
            assert response.status_code == 401
            assert response.json()["detail"]["code"] == "local_session_required"
            assert "set-cookie" not in response.headers
        assert client.get("/api/account", headers={SESSION_PROOF_HEADER: proof}).status_code == 200


def test_non_loopback_peer_is_rejected_at_the_boundary(local_app) -> None:
    client, _sessions, _owner_id = local_app
    remote = TestClient(client.app, base_url=ADDRESS.origin, client=("203.0.113.8", 50000))
    result = remote.get("/api/runtime/client-config", headers={"X-Forwarded-For": LOOPBACK_HOST})
    assert result.status_code == 403
    assert result.json()["detail"]["code"] == "local_peer_invalid"
