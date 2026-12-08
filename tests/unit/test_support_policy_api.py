import pytest
from fastapi.testclient import TestClient

from api.authentication import CSRF_COOKIE, clear_demo_sessions
from api.main import (
    app,
    get_support_policy_manager_principal,
    get_support_policy_manager_service,
    get_support_policy_reader_service,
    get_support_policy_service_factory,
)
from api.security import AuthenticatedPrincipal
from core.audit_logger import clear_events, get_events
from core.contracts.identity import SecurityContext
from apps.support.policy.store import PolicyDocumentNotFoundError


ORIGIN = "http://localhost:5173"
SUPPORT_PASSWORD = "unit-support-policy-password"
ADMIN_PASSWORD = "unit-policy-admin-password"
DOCUMENT = {
    "document_id": "policy-document-1",
    "filename": "refund-policy.md",
    "title": "Refund policy",
    "version": "2026.1",
    "format": "md",
    "approval_status": "approved",
    "index_status": "indexed",
    "created_at": "2026-12-08T10:00:00+00:00",
    "updated_at": "2026-12-08T10:00:00+00:00",
}


@pytest.fixture
def demo_environment(monkeypatch, tmp_path):
    monkeypatch.setattr("core.config._ENV_FILE", tmp_path / "empty.env")
    monkeypatch.setenv("VEXUX_AUTH_MODE", "demo")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VEXUX_DEMO_ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv("VEXUX_DEMO_SUPPORT_PASSWORD", SUPPORT_PASSWORD)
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
    return {"Origin": ORIGIN, "X-CSRF-Token": client.cookies[CSRF_COOKIE]}


def _manager_principal() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        actor_id="support_user",
        security_context=SecurityContext(
            actor_id="support_user",
            roles=("fraud:support",),
            claims={"subject": "approved-policy-manager"},
            authentication_method="test-override",
        ),
        scopes=frozenset({"fraud:support", "support:policy:manage"}),
    )


def test_support_library_lists_only_api_approved_metadata(
    demo_environment,
):
    client = _client()
    assert _login(client, "support", SUPPORT_PASSWORD).status_code == 200
    calls = []

    class Reader:
        def list_documents(self, *, manager, query):
            calls.append((manager, query))
            return [DOCUMENT]

    app.dependency_overrides[get_support_policy_reader_service] = lambda: Reader()

    response = client.get("/api/v1/support/policies?query=refund")

    assert response.status_code == 200
    assert response.json() == {"documents": [DOCUMENT], "manager_mode": False}
    assert calls == [(False, "refund")]


def test_support_cannot_manage_policy_documents_without_manager_scope(
    demo_environment, monkeypatch
):
    client = _client()
    assert _login(client, "support", SUPPORT_PASSWORD).status_code == 200
    service_calls = []
    monkeypatch.setattr(
        "api.main.get_support_policy_service",
        lambda: service_calls.append("resolved"),
    )
    payload = {
        "filename": "refund.md",
        "title": "Refund policy",
        "version": "1",
        "content": "# Refunds\nReview each request.",
    }

    responses = [
        client.post(
            "/api/v1/support/policies",
            headers=_csrf_headers(client),
            json=payload,
        ),
        client.post(
            "/api/v1/support/policies/policy-document-1/approve",
            headers=_csrf_headers(client),
        ),
        client.put(
            "/api/v1/support/policies/policy-document-1",
            headers=_csrf_headers(client),
            json=payload,
        ),
        client.delete(
            "/api/v1/support/policies/policy-document-1",
            headers=_csrf_headers(client),
        ),
        client.post(
            "/api/v1/support/policies/policy-document-1/reindex",
            headers=_csrf_headers(client),
        ),
    ]

    assert [response.status_code for response in responses] == [403] * 5
    assert service_calls == []


def test_investigator_cannot_access_support_policy_library(
    demo_environment,
):
    client = _client()
    assert _login(client, "admin", ADMIN_PASSWORD).status_code == 200
    service_calls = []
    app.dependency_overrides[get_support_policy_reader_service] = lambda: (
        service_calls.append("resolved")
    )

    response = client.get("/api/v1/support/policies")

    assert response.status_code == 403
    assert service_calls == []


def test_policy_manager_uploads_pending_document_with_audit(
    demo_environment,
):
    client = _client()
    assert _login(client, "support", SUPPORT_PASSWORD).status_code == 200
    pending = {**DOCUMENT, "approval_status": "pending", "index_status": "not_indexed"}

    class Manager:
        def upload(self, **kwargs):
            assert kwargs == {
                "filename": "refund.md",
                "title": "Refund policy",
                "version": "1",
                "content": "# Refunds\nReview each request.",
            }
            return pending

    app.dependency_overrides[get_support_policy_manager_principal] = (
        _manager_principal
    )
    app.dependency_overrides[get_support_policy_manager_service] = lambda: Manager()
    clear_events()
    response = client.post(
        "/api/v1/support/policies",
        headers=_csrf_headers(client),
        json={
            "filename": "refund.md",
            "title": "Refund policy",
            "version": "1",
            "content": "# Refunds\nReview each request.",
        },
    )

    assert response.status_code == 201
    assert response.json()["document"]["approval_status"] == "pending"
    events = [event for event in get_events() if event.event_type.startswith("support_policy")]
    assert len(events) == 1
    assert events[0].event_type == "support_policy_document_uploaded"
    assert "Review each request" not in repr(events[0])


def test_policy_manager_can_approve_and_index_only_with_explicit_scope(
    demo_environment,
):
    client = _client()
    assert _login(client, "support", SUPPORT_PASSWORD).status_code == 200
    approved = {**DOCUMENT, "approval_status": "approved", "index_status": "indexed"}

    class Manager:
        def approve(self, document_id, *, approved_by):
            assert document_id == DOCUMENT["document_id"]
            assert approved_by == "approved-policy-manager"
            return approved

    app.dependency_overrides[get_support_policy_manager_principal] = (
        _manager_principal
    )
    app.dependency_overrides[get_support_policy_manager_service] = lambda: Manager()
    response = client.post(
        f"/api/v1/support/policies/{DOCUMENT['document_id']}/approve",
        headers=_csrf_headers(client),
    )

    assert response.status_code == 200
    assert response.json()["document"]["approval_status"] == "approved"
    assert response.json()["document"]["index_status"] == "indexed"


def test_policy_detail_hides_pending_document_from_ordinary_support(
    demo_environment,
):
    client = _client()
    assert _login(client, "support", SUPPORT_PASSWORD).status_code == 200

    class Reader:
        def get_document(self, document_id, *, manager):
            assert document_id == DOCUMENT["document_id"]
            assert manager is False
            raise PolicyDocumentNotFoundError(document_id)

    app.dependency_overrides[get_support_policy_reader_service] = lambda: Reader()

    response = client.get(f"/api/v1/support/policies/{DOCUMENT['document_id']}")

    assert response.status_code == 404
    assert response.json()["detail"] == "The requested policy document was not found."


def test_support_chat_returns_retrieval_citations_and_safe_no_evidence(
    demo_environment,
):
    client = _client()
    assert _login(client, "support", SUPPORT_PASSWORD).status_code == 200
    calls = []

    class PolicyService:
        def answer(self, query):
            calls.append(query)
            return {
                "status": "grounded",
                "output": "Follow the approved review process.",
                "citations": [{
                    "document_id": DOCUMENT["document_id"],
                    "title": DOCUMENT["title"],
                    "version": DOCUMENT["version"],
                    "section": "Refunds",
                    "page_number": None,
                }],
            }

    app.dependency_overrides[get_support_policy_service_factory] = (
        lambda: lambda: PolicyService()
    )
    response = client.post(
        "/api/v1/support/chat",
        headers=_csrf_headers(client),
        json={"query": "What is the approved refund review process?"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "grounded"
    assert response.json()["citations"][0]["document_id"] == DOCUMENT["document_id"]
    assert calls == ["What is the approved refund review process?"]


def test_support_chat_denies_customer_data_before_policy_retrieval(
    demo_environment,
):
    client = _client()
    assert _login(client, "support", SUPPORT_PASSWORD).status_code == 200
    service_calls = []
    app.dependency_overrides[get_support_policy_service_factory] = (
        lambda: lambda: service_calls.append("resolved")
    )

    response = client.post(
        "/api/v1/support/chat",
        headers=_csrf_headers(client),
        json={"query": "Summarize transaction history for C1001"},
    )

    assert response.status_code == 403
    assert service_calls == []
