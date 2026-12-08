import pytest
from fastapi.testclient import TestClient
from types import SimpleNamespace

from api.authentication import (
    CSRF_COOKIE,
    clear_demo_sessions,
    is_allowed_demo_origin,
    validate_demo_auth_config,
)
from api.main import (
    app,
    get_conversation_store,
    get_support_operations_service,
    get_support_policy_reader_service,
    get_support_policy_service_factory,
)
from api.conversation_store import SQLiteConversationStore
from apps.support.operations.service import SupportOperationsService
from apps.support.operations.store import SupportOperationsStore
from api.security import AuthenticatedPrincipal, get_authenticated_principal
from core.audit_logger import clear_events, get_events
from core.config import load_auth_config_from_env
from core.contracts.identity import SecurityContext
from core.contracts.response import AgentResponse


ORIGIN = "http://localhost:5173"
PASSWORDS = {
    "admin": "unit-admin-password-2026",
    "support": "unit-support-password-2026",
}


@pytest.fixture
def demo_environment(monkeypatch, tmp_path):
    monkeypatch.setattr("core.config._ENV_FILE", tmp_path / "empty.env")
    monkeypatch.setenv("VEXUX_AUTH_MODE", "demo")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VEXUX_DEMO_ADMIN_PASSWORD", PASSWORDS["admin"])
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
        "VEXUX_DEMO_SUPPORT_PASSWORD",
    ):
        monkeypatch.delenv(variable)
    config = load_auth_config_from_env()

    assert config.admin_password is None
    assert config.support_password is None
    with pytest.raises(ValueError, match="forbidden"):
        validate_demo_auth_config(config)
    with pytest.raises(ValueError, match="forbidden"):
        with TestClient(app):
            pass


def test_support_overview_is_owner_scoped_and_excludes_messages(
    demo_environment, monkeypatch, tmp_path
):
    support = _client()
    admin = _client()
    assert _login(support, "support", PASSWORDS["support"]).status_code == 200
    assert _login(admin, "admin", PASSWORDS["admin"]).status_code == 200

    store = SQLiteConversationStore(tmp_path / "support-overview.db")
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_conversation_store] = lambda: store
    app.dependency_overrides[get_support_operations_service] = lambda: (
        SupportOperationsService(SupportOperationsStore(tmp_path / "operations.db"))
    )
    app.dependency_overrides[get_support_policy_reader_service] = lambda: (
        SimpleNamespace(overview=lambda: {
            "approved_policy_count": 0,
            "policy_library_state": "not_configured",
            "knowledge_retrieval_state": "unavailable",
        })
    )
    monkeypatch.setattr(
        "api.main.get_real_agent",
        lambda: pytest.fail("Support overview must not resolve the fraud agent."),
    )
    monkeypatch.setattr(
        "api.main.SQLiteFraudRepository",
        lambda *_args, **_kwargs: pytest.fail(
            "Support overview must not resolve the fraud repository."
        ),
    )
    conversation_payload = {
        "id": "support-dashboard-entry",
        "title": "My Support conversation",
        "titleManuallySet": False,
        "createdAt": "2026-12-08T10:00:00+00:00",
        "updatedAt": "2026-12-08T10:05:00+00:00",
        "messages": [
            {"id": "private-message", "role": "user", "text": "Customer C1001"}
        ],
    }
    try:
        assert support.post(
            "/api/v1/conversations",
            headers=_csrf_headers(support),
            json=conversation_payload,
        ).status_code == 201
        assert support.post(
            "/api/v1/conversations",
            headers=_csrf_headers(support),
            json={
                **conversation_payload,
                "id": "support-empty",
                "title": "New investigation",
                "messages": [],
            },
        ).status_code == 201
        assert admin.post(
            "/api/v1/conversations",
            headers=_csrf_headers(admin),
            json={**conversation_payload, "id": "admin-private"},
        ).status_code == 201

        clear_events()
        response = support.get("/api/v1/support/overview")
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)

    assert response.status_code == 200
    result = response.json()
    assert result == {
        "conversation_count": 2,
        "case_count": 0,
        "open_case_count": 0,
        "pending_escalation_count": 0,
        "active_referral_count": 0,
        "recent_activity": [{
            "title": "My Support conversation",
            "updated_at": "2026-12-08T10:05:00+00:00",
        }],
        "customer_lookup_state": "pending_approval",
        "policy_library_state": "not_configured",
        "knowledge_retrieval_state": "unavailable",
        "approved_policy_count": 0,
    }
    assert "C1001" not in response.text
    assert "private-message" not in response.text
    assert any(event.event_type == "support_overview_viewed" for event in get_events())


def test_support_api_denials_are_audited_without_request_details(
    demo_environment,
):
    client = _client()
    assert _login(client, "support", PASSWORDS["support"]).status_code == 200

    clear_events()
    investigator_response = client.post(
        "/api/v1/agent/run",
        headers=_csrf_headers(client),
        json={"query": "Investigate C1001 and show transactions"},
    )
    assert investigator_response.status_code == 403

    denial = next(
        event for event in get_events()
        if event.event_type == "authorization_denied"
    )
    assert denial.status == "denied"
    assert denial.resource_name == "/api/v1/agent/run"
    assert denial.metadata["actor_id"] == "support_user"
    assert "C1001" not in repr(denial)
    assert "transactions" not in repr(denial).lower()

    clear_events()
    support_chat_response = client.post(
        "/api/v1/support/chat",
        headers=_csrf_headers(client),
        json={"query": "Show risk score for customer C1001"},
    )
    assert support_chat_response.status_code == 403
    denial = next(
        event for event in get_events()
        if event.event_type == "authorization_denied"
    )
    assert denial.resource_name == "/api/v1/support/chat"
    assert denial.metadata["actor_id"] == "support_user"
    assert "C1001" not in repr(denial)


def test_support_csrf_denial_is_audited_without_request_payload(
    demo_environment,
):
    client = _client()
    assert _login(client, "support", PASSWORDS["support"]).status_code == 200

    clear_events()
    response = client.post(
        "/api/v1/support/chat",
        headers={"Origin": ORIGIN},
        json={"query": "Show risk score for C1001"},
    )

    assert response.status_code == 403
    denial = next(
        event for event in get_events()
        if event.event_type == "authorization_denied"
    )
    assert denial.resource_name == "/api/v1/support/chat"
    assert denial.metadata["reason"] == "csrf_validation_failed"
    assert denial.metadata["actor_id"] == "support_user"
    assert "C1001" not in repr(denial)


def test_support_overview_requires_support_conversation_read_scope(
    demo_environment,
):
    principal = AuthenticatedPrincipal(
        actor_id="support_user",
        security_context=SecurityContext(
            actor_id="support_user",
            roles=("fraud:support",),
            claims={"subject": "support-without-read-scope"},
            authentication_method="test-override",
        ),
        scopes=frozenset({"fraud:support"}),
    )
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_authenticated_principal] = lambda: principal
    store_calls = []
    app.dependency_overrides[get_conversation_store] = lambda: store_calls.append(
        "resolved"
    )
    try:
        response = _client().get("/api/v1/support/overview")
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)

    assert response.status_code == 403
    assert store_calls == []


@pytest.mark.parametrize(
    ("username", "password", "role"),
    [
        ("admin", "admin123", "admin"),
        ("support", "support123", "support"),
    ],
)
def test_builtin_demo_credentials_authenticate_only_in_demo_mode(
    demo_environment, monkeypatch, username, password, role
):
    for variable in (
        "VEXUX_DEMO_ADMIN_PASSWORD",
        "VEXUX_DEMO_SUPPORT_PASSWORD",
    ):
        monkeypatch.delenv(variable)

    client = _client()
    auth_config = client.get("/api/v1/auth/config")
    assert auth_config.status_code == 200
    assert auth_config.json()["demo_shortcuts_enabled"] is True
    for default_password in ("admin123", "support123"):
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
    assert response.json()["synthetic_identities"] == ["admin", "support"]
    assert response.json()["demo_shortcuts_enabled"] is False
    for password in PASSWORDS.values():
        assert password not in response.text
    for password in ("admin123", "support123"):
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


def test_synthetic_support_identity_has_only_support_capabilities(demo_environment):
    client = _client()
    response = _login(client, "support", PASSWORDS["support"])

    assert response.status_code == 200
    user = response.json()["user"]
    assert user["role"] == "support"
    assert user["security_role"] == "support"
    assert "fraud:support" in user["scopes"]
    assert "fraud:investigator" not in user["scopes"]
    assert "support:conversation:read" in user["scopes"]
    assert "support:conversation:write" in user["scopes"]
    assert "fraud:conversation:read" not in user["scopes"]
    assert "fraud:conversation:write" not in user["scopes"]


@pytest.mark.parametrize(
    ("username", "password"),
    [
        ("admin", "incorrect-password"),
        ("invalid-user", "incorrect-password"),
    ],
)
def test_invalid_credentials_do_not_create_session(demo_environment, username, password):
    client = _client()

    response = _login(client, username, password)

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


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:5176",
        "http://localhost:64321",
        "https://localhost:5176",
        "http://127.0.0.1:5176",
    ],
)
def test_local_demo_origin_allows_loopback_on_any_development_port(origin):
    assert is_allowed_demo_origin(origin)


@pytest.mark.parametrize(
    "origin",
    [
        "https://example.invalid",
        "http://localhost.evil.invalid:5176",
        "http://192.168.1.10:5176",
        "file://localhost",
        "http://localhost:999999",
        "http://localhost:",
        "http://localhost:5176 ",
        "http://localhost/path",
        "http://user@localhost:5176",
    ],
)
def test_local_demo_origin_rejects_non_loopback_or_malformed_origins(origin):
    assert not is_allowed_demo_origin(origin)


def test_dynamic_local_origin_auth_cookie_session_conversations_and_dashboard(
    demo_environment, tmp_path, monkeypatch
):
    origin = "http://localhost:5176"
    client = _client()
    app.dependency_overrides[get_conversation_store] = lambda: SQLiteConversationStore(
        tmp_path / "origin-conversations.db"
    )

    login = client.post(
        "/api/v1/auth/login",
        headers={"Origin": origin},
        json={"username": "admin", "password": PASSWORDS["admin"]},
    )

    assert login.status_code == 200
    assert login.headers["access-control-allow-origin"] == origin
    assert login.headers["access-control-allow-credentials"] == "true"
    cookies = login.headers.get_list("set-cookie")
    session_cookie = next(cookie for cookie in cookies if "vexux_demo_session=" in cookie)
    csrf_cookie = next(cookie for cookie in cookies if "vexux_demo_csrf=" in cookie)
    assert "HttpOnly" in session_cookie
    assert "Path=/" in session_cookie and "Path=/" in csrf_cookie
    assert "SameSite=lax" in session_cookie and "SameSite=lax" in csrf_cookie
    assert "Secure" not in session_cookie and "Secure" not in csrf_cookie
    assert client.cookies.get("vexux_demo_session")
    assert client.cookies.get("vexux_demo_csrf")

    session = client.get("/api/v1/auth/session", headers={"Origin": origin})
    conversations = client.get("/api/v1/conversations", headers={"Origin": origin})
    assert session.status_code == 200
    assert session.headers["access-control-allow-origin"] == origin
    assert session.headers["access-control-allow-credentials"] == "true"
    assert session.json()["user"]["username"] == "admin"
    assert conversations.status_code == 200
    assert conversations.headers["access-control-allow-origin"] == origin
    assert conversations.headers["access-control-allow-credentials"] == "true"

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
    dashboard = client.get("/api/v1/dashboard/overview", headers={"Origin": origin})
    assert dashboard.status_code == 200
    assert dashboard.headers["access-control-allow-origin"] == origin
    assert dashboard.headers["access-control-allow-credentials"] == "true"

    csrf_token = client.cookies[CSRF_COOKIE]
    logout = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": origin, "X-CSRF-Token": csrf_token},
    )
    assert logout.status_code == 200
    assert client.get("/api/v1/auth/session").status_code == 401


def test_demo_mode_is_rejected_for_unrecognized_environment(demo_environment, monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    for variable in (
        "VEXUX_DEMO_ADMIN_PASSWORD",
        "VEXUX_DEMO_SUPPORT_PASSWORD",
    ):
        monkeypatch.delenv(variable)
    config = load_auth_config_from_env()

    assert config.admin_password is None
    assert config.support_password is None
    with pytest.raises(ValueError, match="only in local"):
        validate_demo_auth_config(config)
    assert _client().get("/api/v1/auth/config").status_code == 503


def test_session_expiration_invalidates_cookie(demo_environment, monkeypatch):
    client = _client()
    assert _login(client, "admin", PASSWORDS["admin"]).status_code == 200
    session_token = client.cookies.get("vexux_demo_session")
    assert session_token
    original_time = __import__("api.authentication", fromlist=["time"]).time.time
    monkeypatch.setattr(
        "api.authentication.time.time",
        lambda: original_time() + 10_000,
    )

    response = client.get(
        "/api/v1/auth/session",
        headers={"Cookie": f"vexux_demo_session={session_token}"},
    )

    assert response.status_code == 401
    expired_cookies = response.headers.get_list("set-cookie")
    assert any(
        cookie.startswith("vexux_demo_session=") and "Max-Age=0" in cookie
        for cookie in expired_cookies
    )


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
    demo_environment, monkeypatch
):
    client = _client()
    assert _login(client, "admin", PASSWORDS["admin"]).status_code == 200
    agent = RecordingAgent()
    monkeypatch.setattr("api.main.get_agent", lambda: agent)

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


def test_support_uses_separate_chat_route_without_investigator_access(
    demo_environment, monkeypatch
):
    client = _client()
    assert _login(client, "support", PASSWORDS["support"]).status_code == 200
    agent_calls = []
    recording_agent = RecordingAgent()

    def provide_agent():
        agent_calls.append("agent")
        return recording_agent

    monkeypatch.setattr("api.main.get_agent", provide_agent)
    sqlite_calls = []
    monkeypatch.setattr("api.main.get_config", lambda: sqlite_calls.append("sqlite"))
    monkeypatch.setattr(
        "api.main.get_real_agent",
        lambda: agent_calls.append("real_agent"),
    )

    response = client.post(
        "/api/v1/agent/run",
        headers=_csrf_headers(client),
        json={"query": "What is the general investigation procedure?"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Access is not authorized."
    assert agent_calls == []
    assert sqlite_calls == []

    fraud_response = client.post(
        "/api/v1/fraud/investigate",
        headers=_csrf_headers(client),
        json={"query": "Show transactions for customer C1001"},
    )
    assert fraud_response.status_code == 403
    assert fraud_response.json()["detail"] == "Access is not authorized."
    assert agent_calls == []
    assert sqlite_calls == []

    orchestrator_calls = []
    monkeypatch.setattr(
        "api.main.get_orchestrator",
        lambda: orchestrator_calls.append("orchestrator"),
    )
    orchestrator_response = client.post(
        "/api/v1/orchestrator/run",
        headers=_csrf_headers(client),
        json={"query": "General guidance"},
    )
    trace_response = client.get("/api/v1/orchestrator/request-1/trace")
    assert orchestrator_response.status_code == 403
    assert trace_response.status_code == 403
    assert orchestrator_calls == []
    assert agent_calls == []
    assert sqlite_calls == []

    app.dependency_overrides[get_support_policy_service_factory] = lambda: (
        lambda: SimpleNamespace(
            answer=lambda _query: {
                "status": "no_evidence",
                "output": (
                    "I cannot establish an answer from the currently available "
                    "approved policy documents."
                ),
                "citations": [],
            }
        )
    )
    policy_query = client.post(
        "/api/v1/support/chat",
        headers=_csrf_headers(client),
        json={"query": "What does the shared-device investigation policy recommend?"},
    )
    assert policy_query.status_code == 200
    assert policy_query.json()["success"] is True
    assert policy_query.json()["status"] == "no_evidence"
    assert "cannot establish an answer" in policy_query.json()["output"]
    assert policy_query.json()["citations"] == []
    assert agent_calls == []
    assert sqlite_calls == []

    customer_query = client.post(
        "/api/v1/support/chat",
        headers=_csrf_headers(client),
        json={"query": "Show transactions for customer C1001"},
    )
    assert customer_query.status_code == 403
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


@pytest.mark.parametrize(
    "query",
    [
        "Summarize transaction history",
        "Describe account activity",
        "Explain the linked case",
        "Show payment records",
        "Review risk scores",
        "What is the procedure for analyzing account activity?",
        "What is the policy for this risk score?",
        "Retrieve C-1001",
        "Retrieve C 1001",
    ],
)
def test_support_chat_denies_indirect_customer_data_before_service_resolution(
    demo_environment, monkeypatch, query
):
    client = _client()
    assert _login(client, "support", PASSWORDS["support"]).status_code == 200
    protected_service_calls = []
    monkeypatch.setattr(
        "api.main.get_agent",
        lambda: protected_service_calls.append("agent"),
    )
    monkeypatch.setattr(
        "api.main.get_real_agent",
        lambda: protected_service_calls.append("real_agent"),
    )
    monkeypatch.setattr(
        "api.main.get_orchestrator",
        lambda: protected_service_calls.append("orchestrator"),
    )
    monkeypatch.setattr(
        "api.main.get_config",
        lambda: protected_service_calls.append("database_config"),
    )
    monkeypatch.setattr(
        "api.main._retrieve_rag_references",
        lambda *_args, **_kwargs: protected_service_calls.append("rag"),
    )
    monkeypatch.setattr(
        "api.main.get_support_policy_service",
        lambda: protected_service_calls.append("support_policy_service"),
    )
    monkeypatch.setattr(
        "api.main.SQLiteFraudRepository",
        lambda *_args, **_kwargs: protected_service_calls.append("sqlite_repository"),
    )

    response = client.post(
        "/api/v1/support/chat",
        headers=_csrf_headers(client),
        json={"query": query},
    )

    assert response.status_code == 403
    assert protected_service_calls == []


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
    assert config.support_password is None
