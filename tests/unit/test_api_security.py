import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException
from starlette.authentication import AuthCredentials, SimpleUser
from starlette.requests import Request

from api.main import app, _principal_session_id
from api.security import (
    AuthenticatedPrincipal,
    get_authenticated_principal,
    get_investigator_principal,
    get_support_principal,
)
from apps.fraud.policy import FraudPolicy
from core.contracts.execution import AgentContext, Task
from core.contracts.identity import SecurityContext
from agent.execution_manager import ExecutionManager
from core.knowledge.registry import KnowledgeSourceRegistry


def _principal(*scopes):
    scopes = frozenset(scopes)
    actor = (
        "support_user"
        if "fraud:support" in scopes
        else "investigator"
        if "fraud:investigator" in scopes
        else None
    )
    if actor is None:
        raise ValueError("A test principal requires a supported role scope.")
    role = (
        "fraud:investigator"
        if actor == "investigator"
        else "fraud:support"
    )
    customer_ids = tuple(
        scope.removeprefix("fraud:customer:")
        for scope in scopes
        if scope.startswith("fraud:customer:")
        and scope != "fraud:customer:*"
    )
    return AuthenticatedPrincipal(
        actor_id=actor,
        security_context=SecurityContext(
            actor_id=actor,
            roles=(role,),
            claims={
                "subject": "security-test",
                "scopes": tuple(sorted(scopes)),
                "customer_ids": customer_ids,
                "global_customer_access": "fraud:customer:*" in scopes,
            },
            authentication_method="test-override",
        ),
        scopes=scopes,
    )


def _request_with_identity(scopes):
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [],
        "user": SimpleUser("verified-user"),
        "auth": AuthCredentials(scopes),
    }
    return Request(scope, receive=lambda: None)


def test_authenticated_asgi_identity_builds_scoped_security_context():
    principal = get_authenticated_principal(_request_with_identity([
        "fraud:investigator",
        "fraud:customer:C1001",
    ]))

    assert principal.actor_id == "investigator"
    assert principal.security_context.claims["subject"] == "verified-user"
    assert principal.security_context.claims["customer_ids"] == ("C1001",)
    assert principal.has_global_customer_access is False


def test_support_identity_is_not_an_investigator_even_with_both_role_scopes():
    principal = get_authenticated_principal(_request_with_identity([
        "fraud:support",
        "fraud:investigator",
    ]))

    assert principal.actor_id == "support_user"
    with pytest.raises(HTTPException) as investigator_error:
        get_investigator_principal(principal)
    assert investigator_error.value.status_code == 403


def test_support_dependency_requires_support_role_and_scope():
    support = _principal("fraud:support", "support:conversation:read")

    assert get_support_principal(support) is support
    with pytest.raises(HTTPException) as error:
        get_support_principal(_principal("fraud:investigator"))
    assert error.value.status_code == 403


def test_conversation_session_namespace_isolated_by_authenticated_subject():
    first = _principal("fraud:investigator", "fraud:customer:*")
    first = AuthenticatedPrincipal(
        actor_id=first.actor_id,
        security_context=SecurityContext(
            actor_id=first.actor_id,
            roles=first.security_context.roles,
            claims={"subject": "investigator-one"},
            authentication_method="test-override",
        ),
        scopes=first.scopes,
    )
    second = AuthenticatedPrincipal(
        actor_id=first.actor_id,
        security_context=SecurityContext(
            actor_id=first.actor_id,
            roles=first.security_context.roles,
            claims={"subject": "investigator-two"},
            authentication_method="test-override",
        ),
        scopes=first.scopes,
    )

    assert _principal_session_id("same-session", first) != _principal_session_id(
        "same-session",
        second,
    )


def test_unauthenticated_fraud_request_fails_before_agent_composition(monkeypatch):
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides.clear()
    composition_calls = []
    monkeypatch.setattr(
        "api.main.get_real_agent",
        lambda: composition_calls.append("called"),
    )
    try:
        response = TestClient(app).post(
            "/api/v1/fraud/investigate",
            json={"query": "Investigate C1001", "user_id": "investigator"},
        )
        assert response.status_code == 401
        assert composition_calls == []
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)


def test_customer_scope_denial_precedes_source_read():
    class CountingSource:
        name = "business_db"

        def __init__(self):
            self.calls = 0

        def retrieve(self, *_args, **_kwargs):
            self.calls += 1
            return []

    source = CountingSource()
    sources = KnowledgeSourceRegistry()
    sources.register(source)
    manager = ExecutionManager(
        knowledge_source_registry=sources,
        policy=FraudPolicy(),
    )
    result = manager.execute(
        Task(
            id="customer-query",
            description="Read customer transactions",
            input={
                "query": "SELECT transaction_id FROM transactions WHERE customer_id = %s",
                "source": "business_db",
                "parameters": ("C1002",),
            },
            metadata={"capability": "retrieval"},
        ),
        AgentContext(
            request_id="customer-scope-test",
            user_id="investigator",
            security_context=SecurityContext(
                actor_id="investigator",
                roles=("fraud:investigator",),
                claims={
                    "customer_ids": ("C1001",),
                    "global_customer_access": False,
                },
            ),
        ),
    )

    assert result.success is False
    assert result.metadata["authorization_denied"] is True
    assert source.calls == 0


def test_body_actor_cannot_override_missing_customer_scope(monkeypatch):
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides.clear()
    app.dependency_overrides[get_authenticated_principal] = lambda: _principal(
        "fraud:investigator",
        "fraud:customer:C1001",
    )
    composition_calls = []
    monkeypatch.setattr(
        "api.main.get_real_agent",
        lambda: composition_calls.append("called"),
    )
    try:
        response = TestClient(app).post(
            "/api/v1/fraud/investigate",
            json={"query": "Investigate C1002", "user_id": "investigator"},
        )
        assert response.status_code == 403
        assert composition_calls == []
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)


def test_dashboard_requires_explicit_privileged_scope_before_read(monkeypatch):
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides.clear()
    app.dependency_overrides[get_authenticated_principal] = lambda: _principal(
        "fraud:investigator",
        "fraud:customer:*",
    )
    source_calls = []
    monkeypatch.setattr(
        "api.main.get_config",
        lambda: source_calls.append("sqlite"),
    )
    monkeypatch.setattr(
        "api.main.get_real_agent",
        lambda: source_calls.append("neo4j"),
    )
    try:
        response = TestClient(app).get("/api/v1/dashboard/overview")
        assert response.status_code == 403
        assert source_calls == []
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
