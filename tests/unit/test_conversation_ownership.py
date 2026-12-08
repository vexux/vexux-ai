from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from api.authentication import CSRF_COOKIE, clear_demo_sessions
from api.conversation_store import SQLiteConversationStore
from api.main import app, get_conversation_store
from api.security import AuthenticatedPrincipal, get_authenticated_principal
from core.audit_logger import clear_events, get_events
from core.contracts.identity import SecurityContext


ORIGIN = "http://localhost:5173"


@pytest.fixture
def conversation_environment(monkeypatch, tmp_path):
    database_path = tmp_path / "conversations.db"
    monkeypatch.setattr("core.config._ENV_FILE", tmp_path / "empty.env")
    monkeypatch.setenv("VEXUX_AUTH_MODE", "demo")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VEXUX_DEMO_ADMIN_PASSWORD", "test-admin-password")
    monkeypatch.setenv("VEXUX_DEMO_SUPPORT_PASSWORD", "test-support-password")
    clear_demo_sessions()
    overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_conversation_store] = lambda: SQLiteConversationStore(database_path)
    yield database_path
    clear_demo_sessions()
    app.dependency_overrides.clear()
    app.dependency_overrides.update(overrides)


def _client() -> TestClient:
    return TestClient(app)


def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"username": username, "password": password},
    )
    assert response.status_code == 200


def _csrf_headers(client: TestClient) -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": client.cookies[CSRF_COOKIE]}


def _conversation(conversation_id: str, title: str = "Owned history") -> dict:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": conversation_id,
        "title": title,
        "titleManuallySet": False,
        "createdAt": now,
        "updatedAt": now,
        "messages": [],
    }


def test_admin_and_support_conversations_are_isolated_for_all_operations(
    conversation_environment,
):
    admin = _client()
    support = _client()
    _login(admin, "admin", "test-admin-password")
    created_by_admin = admin.post(
        "/api/v1/conversations",
        headers=_csrf_headers(admin),
        json={**_conversation("admin-private"), "owner_id": "support"},
    )
    assert created_by_admin.status_code == 201

    _login(support, "support", "test-support-password")
    assert support.get("/api/v1/conversations").status_code == 200
    assert support.get("/api/v1/conversations/admin-private").status_code == 404
    assert support.put(
        "/api/v1/conversations/admin-private",
        headers=_csrf_headers(support),
        json=_conversation("admin-private", "Changed by Support"),
    ).status_code == 404
    assert support.patch(
        "/api/v1/conversations/admin-private/title",
        headers=_csrf_headers(support),
        json={"title": "Changed by Support"},
    ).status_code == 404
    assert support.post(
        "/api/v1/conversations/admin-private/messages",
        headers=_csrf_headers(support),
        json={"id": "message", "role": "user", "text": "unauthorized"},
    ).status_code == 404
    assert support.delete(
        "/api/v1/conversations/admin-private",
        headers=_csrf_headers(support),
    ).status_code == 404
    assert admin.get("/api/v1/conversations/admin-private").status_code == 200

    created_by_support = support.post(
        "/api/v1/conversations",
        headers=_csrf_headers(support),
        json=_conversation("support-private"),
    )
    assert created_by_support.status_code == 201
    assert support.get("/api/v1/conversations/support-private").status_code == 200

    admin.post(
        "/api/v1/auth/logout",
        headers=_csrf_headers(admin),
    )
    _login(admin, "admin", "test-admin-password")
    assert admin.get("/api/v1/conversations/admin-private").status_code == 200
    assert admin.get("/api/v1/conversations/support-private").status_code == 404

    _login(support, "support", "test-support-password")
    assert support.get("/api/v1/conversations/support-private").status_code == 200
    assert support.get("/api/v1/conversations/admin-private").status_code == 404


def test_support_foreign_conversation_attempt_is_audited_without_id(
    conversation_environment,
):
    support = _client()
    investigator = _client()
    _login(support, "support", "test-support-password")
    _login(investigator, "admin", "test-admin-password")
    created = support.post(
        "/api/v1/conversations",
        headers=_csrf_headers(support),
        json=_conversation("support-audited-private"),
    )
    assert created.status_code == 201

    clear_events()
    response = investigator.get(
        "/api/v1/conversations/support-audited-private"
    )

    assert response.status_code == 404
    denial = next(
        event for event in get_events()
        if event.event_type == "authorization_denied"
    )
    assert denial.status == "denied"
    assert denial.metadata["reason"] == "conversation_missing_or_not_owned"
    assert "support-audited-private" not in repr(denial)


def test_support_conversation_routes_require_dedicated_scope(
    conversation_environment,
):
    principal = AuthenticatedPrincipal(
        actor_id="support_user",
        security_context=SecurityContext(
            actor_id="support_user",
            roles=("fraud:support",),
            claims={"subject": "support-without-conversation-scope"},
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
        response = _client().get("/api/v1/conversations")
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)

    assert response.status_code == 403
    assert store_calls == []


def test_support_conversation_writes_require_write_scope(conversation_environment):
    principal = AuthenticatedPrincipal(
        actor_id="support_user",
        security_context=SecurityContext(
            actor_id="support_user",
            roles=("fraud:support",),
            claims={"subject": "support-read-only"},
            authentication_method="test-override",
        ),
        scopes=frozenset({"fraud:support", "support:conversation:read"}),
    )
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_authenticated_principal] = lambda: principal
    store_calls = []
    app.dependency_overrides[get_conversation_store] = lambda: store_calls.append(
        "resolved"
    )
    try:
        response = _client().post(
            "/api/v1/conversations",
            json=_conversation("unauthorized-write"),
        )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)

    assert response.status_code == 403
    assert store_calls == []


def test_conversation_history_survives_store_recreation(conversation_environment):
    client = _client()
    _login(client, "admin", "test-admin-password")
    created = client.post(
        "/api/v1/conversations",
        headers=_csrf_headers(client),
        json=_conversation("persistent-history"),
    )
    assert created.status_code == 201

    client.post("/api/v1/auth/logout", headers=_csrf_headers(client))
    _login(client, "admin", "test-admin-password")
    recreated_store = SQLiteConversationStore(conversation_environment)
    owner_hash = __import__("hashlib").sha256(
        b"vexux-conversation-owner:admin"
    ).hexdigest()

    assert recreated_store.get_for_owner(owner_hash, "persistent-history")["title"] == "Owned history"
    assert client.get("/api/v1/conversations/persistent-history").status_code == 200


def test_deleting_last_conversation_creates_persistent_empty_replacement(
    conversation_environment,
):
    client = _client()
    _login(client, "support", "test-support-password")
    initial = client.get("/api/v1/conversations").json()
    assert len(initial) == 1
    deleted_id = initial[0]["id"]

    response = client.delete(
        f"/api/v1/conversations/{deleted_id}",
        headers=_csrf_headers(client),
    )

    assert response.status_code == 204
    remaining = client.get("/api/v1/conversations").json()
    assert len(remaining) == 1
    assert remaining[0]["id"] != deleted_id
    assert remaining[0]["messages"] == []


def test_deleted_pending_request_cannot_recreate_or_cross_attach_messages(
    conversation_environment,
):
    client = _client()
    _login(client, "admin", "test-admin-password")
    headers = _csrf_headers(client)
    for conversation_id in ("pending-request", "surviving-request"):
        assert client.post(
            "/api/v1/conversations",
            headers=headers,
            json=_conversation(conversation_id, conversation_id),
        ).status_code == 201

    assert client.delete(
        "/api/v1/conversations/pending-request",
        headers=headers,
    ).status_code == 204
    late_response = client.post(
        "/api/v1/conversations/pending-request/messages",
        headers=headers,
        json={"id": "late-response", "role": "assistant", "text": "Late result"},
    )
    surviving_response = client.post(
        "/api/v1/conversations/surviving-request/messages",
        headers=headers,
        json={"id": "right-response", "role": "assistant", "text": "Correct result"},
    )

    assert late_response.status_code == 404
    assert surviving_response.status_code == 200
    assert client.get("/api/v1/conversations/pending-request").status_code == 404
    assert client.get("/api/v1/conversations/surviving-request").json()["messages"] == [
        {"id": "right-response", "role": "assistant", "text": "Correct result"}
    ]


def test_rename_and_automatic_title_are_persisted_without_overwriting_manual_title(
    conversation_environment,
):
    client = _client()
    _login(client, "support", "test-support-password")
    conversation = client.get("/api/v1/conversations").json()[0]
    conversation_id = conversation["id"]
    headers = _csrf_headers(client)

    first_user_message = client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=headers,
        json={"id": "user-1", "role": "user", "text": "  Initial   policy question "},
    )
    assert first_user_message.status_code == 200
    assert first_user_message.json()["title"] == "Initial policy question"

    renamed = client.patch(
        f"/api/v1/conversations/{conversation_id}/title",
        headers=headers,
        json={"title": "  Private   support   notes  "},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Private support notes"
    assert renamed.json()["titleManuallySet"] is True

    later_user_message = client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        headers=headers,
        json={"id": "user-2", "role": "user", "text": "A later policy question"},
    )
    assert later_user_message.status_code == 200
    assert later_user_message.json()["title"] == "Private support notes"
    assert client.get(f"/api/v1/conversations/{conversation_id}").json()["title"] == (
        "Private support notes"
    )


def test_unauthenticated_conversation_request_is_rejected_before_store_access(
    conversation_environment, monkeypatch
):
    calls = []

    def store_factory():
        calls.append("store")
        raise AssertionError("Conversation storage should not be initialized anonymously.")

    app.dependency_overrides[get_conversation_store] = store_factory
    response = _client().get("/api/v1/conversations")

    assert response.status_code == 401
    assert calls == []
