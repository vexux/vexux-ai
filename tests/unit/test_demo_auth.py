import pytest
from fastapi.testclient import TestClient
from types import SimpleNamespace

from api.authentication import (
    CSRF_COOKIE,
    clear_demo_sessions,
    validate_demo_auth_config,
)
from api.main import app, get_agent
from core.config import load_auth_config_from_env
from core.contracts.response import AgentResponse


ORIGIN = "http://localhost:5173"
PASSWORDS = {
    "admin": "unit-admin-password-2026",
    "analyst": "unit-analyst-password-2026",
    "support": "unit-support-password-2026",
}


@pytest.fixture
def demo_environment(monkeypatch, tmp_path):
    monkeypatch.setattr("core.config._ENV_FILE", tmp_path / "empty.env")
    monkeypatch.setenv("VEXUX_AUTH_MODE", "demo")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VEXUX_DEMO_ADMIN_PASSWORD", PASSWORDS["admin"])
    monkeypatch.setenv("VEXUX_DEMO_ANALYST_PASSWORD", PASSWORDS["analyst"])
    monkeypatch.setenv("VEXUX_DEMO_SUPPORT_PASSWORD", PASSWORDS["support"])
    clear_demo_sessions()
    overrides = app.dependency_overrides.copy()
    app.dependency_overrides.clear()
    yield
    clear_demo_sessions()
    app.dependency_overrides.clear()
    app.dependency_overrides.update(overrides)


def _client() -> TestClient:
    return TestClient(app)


def _login(client: TestClient, username: str, password: str):
    return client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"username": username, "password": password},
    )


def _csrf_headers(client: TestClient) -> dict[str, str]:
    return {
        "Origin": ORIGIN,
        "X-CSRF-Token": client.cookies[CSRF_COOKIE],
    }


class RecordingAgent:
    def __init__(self):
        self.calls = []

    def run(self, query, session_id=None, user_id=None):
        self.calls.append({
            "query": query,
            "session_id": session_id,
            "user_id": user_id,
        })
        return AgentResponse(
            success=True,
            output="Authorized synthetic response.",
            trace=[],
            metadata={"request_id": "auth-test", "session_id": session_id},
        )


def test_demo_mode_is_disabled_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("VEXUX_AUTH_MODE", raising=False)
    monkeypatch.setattr("core.config._ENV_FILE", tmp_path / "empty.env")

    config = load_auth_config_from_env()
    assert config.mode == "disabled"
    assert config.environment == "unset"


def test_demo_mode_is_rejected_for_production_configuration(demo_environment, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    for variable in (
        "VEXUX_DEMO_ADMIN_PASSWORD",
        "VEXUX_DEMO_ANALYST_PASSWORD",
        "VEXUX_DEMO_SUPPORT_PASSWORD",
    ):
        monkeypatch.delenv(variable)
    config = load_auth_config_from_env()

    assert config.admin_password is None
    assert config.analyst_password is None
    assert config.support_password is None
    with pytest.raises(ValueError, match="forbidden"):
        validate_demo_auth_config(config)
    with pytest.raises(ValueError, match="forbidden"):
        with TestClient(app):
            pass


@pytest.mark.parametrize(
    ("username", "password", "role"),
    [
        ("admin", "admin123", "admin"),
        ("analyst", "analyst123", "analyst"),
        ("support", "support123", "support"),
    ],
)
def test_builtin_demo_credentials_authenticate_only_in_demo_mode(
    demo_environment, monkeypatch, username, password, role
):
    for variable in (
        "VEXUX_DEMO_ADMIN_PASSWORD",
        "VEXUX_DEMO_ANALYST_PASSWORD",
        "VEXUX_DEMO_SUPPORT_PASSWORD",
    ):
        monkeypatch.delenv(variable)

    client = _client()
    auth_config = client.get("/api/v1/auth/config")
    assert auth_config.status_code == 200
    assert auth_config.json()["demo_shortcuts_enabled"] is True
    for default_password in ("admin123", "analyst123", "support123"):
        assert default_password not in auth_config.text

    response = _login(client, username, password)

    assert response.status_code == 200
    assert response.json()["user"]["role"] == role
    assert client.get("/api/v1/auth/session").json()["user"]["username"] == username
    assert password not in response.text


def test_auth_config_never_returns_plaintext_credentials(demo_environment):
    response = _client().get("/api/v1/auth/config")

    assert response.status_code == 200
    assert response.json()["demo_enabled"] is True
    assert response.json()["demo_shortcuts_enabled"] is False
    for password in PASSWORDS.values():
        assert password not in response.text
    for password in ("admin123", "analyst123", "support123"):
        assert password not in response.text


def test_login_sets_http_only_session_and_returns_synthetic_user_without_hash(demo_environment):
    client = _client()
    response = _login(client, "admin", PASSWORDS["admin"])

    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"
    assert response.json()["user"]["synthetic_identity"] is True
    assert "password" not in response.json()
    assert "password_hash" not in response.text
    cookie = response.headers["set-cookie"]
    assert "vexux_demo_session=" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    current = client.get("/api/v1/auth/session")
    assert current.status_code == 200
    assert current.json()["user"]["username"] == "admin"


def test_invalid_credentials_do_not_create_session(demo_environment):
    client = _client()

    response = _login(client, "admin", "incorrect-password")

    assert response.status_code == 401
    assert client.cookies.get("vexux_demo_session") is None


def test_empty_password_is_rejected(demo_environment):
    response = _client().post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"username": "admin", "password": ""},
    )

    assert response.status_code == 422


def test_login_rejects_untrusted_origin(demo_environment):
    response = _client().post(
        "/api/v1/auth/login",
        headers={"Origin": "https://example.invalid"},
        json={"username": "admin", "password": "admin123"},
    )

    assert response.status_code == 403


def test_demo_mode_is_rejected_for_unrecognized_environment(demo_environment, monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    for variable in (
        "VEXUX_DEMO_ADMIN_PASSWORD",
        "VEXUX_DEMO_ANALYST_PASSWORD",
        "VEXUX_DEMO_SUPPORT_PASSWORD",
    ):
        monkeypatch.delenv(variable)
    config = load_auth_config_from_env()

    assert config.admin_password is None
    assert config.analyst_password is None
    assert config.support_password is None
    with pytest.raises(ValueError, match="only in local"):
        validate_demo_auth_config(config)
    assert _client().get("/api/v1/auth/config").status_code == 503


def test_session_expiration_invalidates_cookie(demo_environment, monkeypatch):
    client = _client()
    assert _login(client, "analyst", PASSWORDS["analyst"]).status_code == 200
    original_time = __import__("api.authentication", fromlist=["time"]).time.time
    monkeypatch.setattr(
        "api.authentication.time.time",
        lambda: original_time() + 10_000,
    )

    response = client.get("/api/v1/auth/session")

    assert response.status_code == 401
    assert client.cookies.get("vexux_demo_session") is None


def test_unknown_session_cookie_is_rejected_and_cleared(demo_environment):
    client = _client()

    response = client.get(
        "/api/v1/auth/session",
        headers={"Cookie": "vexux_demo_session=invalid-random-session"},
    )

    assert response.status_code == 401
    assert any(
        "Max-Age=0" in cookie
        for cookie in response.headers.get_list("set-cookie")
    )


def test_logout_revokes_session_and_requires_csrf(demo_environment):
    client = _client()
    assert _login(client, "admin", PASSWORDS["admin"]).status_code == 200

    missing_csrf = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ORIGIN},
    )
    assert missing_csrf.status_code == 403

    response = client.post(
        "/api/v1/auth/logout",
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert client.get("/api/v1/auth/session").status_code == 401


def test_unauthenticated_protected_request_returns_401_before_composition(
    demo_environment, monkeypatch
):
    calls = []
    monkeypatch.setattr("api.main.get_real_agent", lambda: calls.append("agent"))

    response = _client().post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate C1001"},
    )

    assert response.status_code == 401
    assert calls == []


def test_admin_has_global_synthetic_customer_access_and_body_user_id_is_ignored(
    demo_environment
):
    client = _client()
    assert _login(client, "admin", PASSWORDS["admin"]).status_code == 200
    agent = RecordingAgent()
    app.dependency_overrides[get_agent] = lambda: agent

    response = client.post(
        "/api/v1/agent/run",
        headers=_csrf_headers(client),
        json={
            "query": "Investigate C9999",
            "session_id": "session-1",
            "user_id": "support_user",
        },
    )

    assert response.status_code == 200
    assert agent.calls[0]["user_id"] == "investigator"
    assert agent.calls[0]["query"] == "Investigate C9999"


def test_admin_dashboard_scope_is_authorized_before_data_access(
    demo_environment, monkeypatch
):
    client = _client()
    assert _login(client, "admin", PASSWORDS["admin"]).status_code == 200

    class DashboardRepository:
        def dashboard_overview(self):
            return {}

    monkeypatch.setattr(
        "api.main.get_config",
        lambda: SimpleNamespace(sql_database_path="synthetic-demo-db"),
    )
    monkeypatch.setattr(
        "api.main.SQLiteFraudRepository",
        lambda _path: DashboardRepository(),
    )
    monkeypatch.setattr("api.main.get_real_agent", lambda: None)

    response = client.get("/api/v1/dashboard/overview")

    assert response.status_code == 200


@pytest.mark.parametrize("customer_id", ["C1001", "C1002"])
def test_analyst_can_access_assigned_customers(demo_environment, customer_id):
    client = _client()
    assert _login(client, "analyst", PASSWORDS["analyst"]).status_code == 200
    agent = RecordingAgent()
    app.dependency_overrides[get_agent] = lambda: agent

    response = client.post(
        "/api/v1/agent/run",
        headers=_csrf_headers(client),
        json={"query": f"Show transactions for {customer_id}"},
    )

    assert response.status_code == 200
    assert len(agent.calls) == 1


def test_analyst_customer_denial_precedes_fraud_composition(demo_environment, monkeypatch):
    client = _client()
    assert _login(client, "analyst", PASSWORDS["analyst"]).status_code == 200
    calls = []
    monkeypatch.setattr("api.main.get_real_agent", lambda: calls.append("agent"))

    response = client.post(
        "/api/v1/fraud/investigate",
        headers=_csrf_headers(client),
        json={"query": "Investigate C1003"},
    )

    assert response.status_code == 403
    assert calls == []


def test_support_has_status_only_and_cannot_execute_investigation(
    demo_environment, monkeypatch
):
    client = _client()
    assert _login(client, "support", PASSWORDS["support"]).status_code == 200
    agent_calls = []
    app.dependency_overrides[get_agent] = lambda: agent_calls.append("agent")
    sqlite_calls = []
    monkeypatch.setattr("api.main.get_config", lambda: sqlite_calls.append("sqlite"))

    response = client.post(
        "/api/v1/agent/run",
        headers=_csrf_headers(client),
        json={"query": "Investigate C1001"},
    )

    assert response.status_code == 403
    assert agent_calls == []
    assert sqlite_calls == []

    dashboard = client.get("/api/v1/dashboard/overview")
    assert dashboard.status_code == 403
    assert sqlite_calls == []

    monkeypatch.setattr(
        "api.main.load_config_from_env",
        lambda: SimpleNamespace(model_provider="fake"),
    )
    monkeypatch.setattr("api.main.get_real_agent", lambda: None)
    status = client.get("/api/v1/status")
    assert status.status_code == 200


def test_post_requests_require_csrf_for_authenticated_sessions(demo_environment):
    client = _client()
    assert _login(client, "admin", PASSWORDS["admin"]).status_code == 200

    response = client.post(
        "/api/v1/fraud/investigate",
        headers={"Origin": ORIGIN},
        json={"query": "Investigate C1001"},
    )

    assert response.status_code == 403


def test_authentication_disabled_rejects_demo_login(monkeypatch, tmp_path):
    monkeypatch.delenv("VEXUX_AUTH_MODE", raising=False)
    monkeypatch.setattr("core.config._ENV_FILE", tmp_path / "empty.env")

    response = _login(_client(), "admin", PASSWORDS["admin"])

    assert response.status_code == 404

    config = load_auth_config_from_env()
    assert config.admin_password is None
    assert config.analyst_password is None
    assert config.support_password is None
