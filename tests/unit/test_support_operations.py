import pytest
from fastapi.testclient import TestClient

from api.authentication import CSRF_COOKIE, clear_demo_sessions
from api.main import app, get_support_operations_service
from apps.support.operations.service import (
    SupportOperationsInputError,
    SupportOperationsService,
)
from apps.support.operations.store import (
    OperationsConflictError,
    OperationsNotFoundError,
    SupportOperationsStore,
)
from core.composition import create_support_operations_service
from core.config import Config


ORIGIN = "http://localhost:5173"
SUPPORT_PASSWORD = "unit-support-operations-password"
ADMIN_PASSWORD = "unit-operations-admin-password"


@pytest.fixture
def demo_environment(monkeypatch, tmp_path):
    monkeypatch.setattr("core.config._ENV_FILE", tmp_path / "empty.env")
    monkeypatch.setenv("MODEL_PROVIDER", "fake")
    monkeypatch.setenv("VEXUX_AUTH_MODE", "demo")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VEXUX_DEMO_ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv("VEXUX_DEMO_SUPPORT_PASSWORD", SUPPORT_PASSWORD)
    monkeypatch.setenv(
        "SUPPORT_OPERATIONS_DB_PATH",
        str(tmp_path / "operations.sqlite3"),
    )
    clear_demo_sessions()
    overrides = app.dependency_overrides.copy()
    app.dependency_overrides.clear()
    service = SupportOperationsService(
        SupportOperationsStore(tmp_path / "operations.sqlite3"),
        referral_categories=("suspicious_activity",),
        escalation_recipients=("support-supervisor",),
    )
    app.dependency_overrides[get_support_operations_service] = lambda: service
    yield service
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


def _create_case(service: SupportOperationsService, owner: str = "support"):
    return service.create_case(
        owner,
        title="Review account access",
        description="A customer reports an access issue.",
        category="account_access",
        priority="normal",
    )


def test_composition_injects_the_separate_operations_store(tmp_path):
    database = tmp_path / "operations.sqlite3"
    service = create_support_operations_service(Config(
        support_operations_db_path=str(database),
        support_fraud_referral_categories=("approved_category",),
        support_escalation_recipients=("approved-recipient",),
    ))

    assert service.store.database_path == database
    assert service.referral_categories == ("approved_category",)
    assert service.escalation_recipients == ("approved-recipient",)


def test_case_visibility_is_owner_and_assignee_scoped(demo_environment):
    service = demo_environment
    owned = _create_case(service)
    other = _create_case(service, "another-support")

    assert [case["case_id"] for case in service.list_cases("support")] == [
        owned["case_id"]
    ]
    assert service.get_case(owned["case_id"], "support")["case_id"] == owned["case_id"]
    with pytest.raises(OperationsNotFoundError):
        service.get_case(other["case_id"], "support")

    assigned = service.assign_case(owned["case_id"], "support", "teammate", frozenset({
        "support:case:assign:teammate"
    }))
    assert assigned["assigned_to"] == "teammate"
    assert service.get_case(owned["case_id"], "teammate")["case_id"] == owned["case_id"]
    assert service.list_cases("teammate")[0]["case_id"] == owned["case_id"]


def test_case_update_notes_filters_and_audit_are_durable(demo_environment):
    service = demo_environment
    case = _create_case(service)
    service.add_note(case["case_id"], "support", "Internal follow-up only.")
    service.update_case(case["case_id"], "support", priority="high")

    assert service.get_case(case["case_id"], "support")["notes"][0]["content"] == (
        "Internal follow-up only."
    )
    assert service.list_cases("support", priority="high", query="account access")
    assert service.list_cases("support", query="no matching record") == []
    overview = service.get_overview("support")
    assert overview["case_count"] == 1
    assert overview["open_case_count"] == 1
    assert overview["recent_activity"][0]["title"].startswith("Review account access")

    with service.store._connect() as connection:
        audit_actions = [
            row["action"]
            for row in connection.execute(
                "SELECT action FROM support_operations_audit ORDER BY timestamp"
            )
        ]
    assert "case_created" in audit_actions
    assert "internal_note_added" in audit_actions
    assert "case_updated" in audit_actions


def test_case_transitions_reject_invalid_state_changes(demo_environment):
    service = demo_environment
    case = _create_case(service)

    with pytest.raises(OperationsConflictError):
        service.update_case(case["case_id"], "support", status="closed")

    service.update_case(case["case_id"], "support", status="in_progress")
    service.update_case(case["case_id"], "support", status="resolved")
    service.update_case(case["case_id"], "support", status="closed")
    with pytest.raises(OperationsConflictError):
        service.update_case(case["case_id"], "support", status="open")


def test_escalation_recipients_and_referral_categories_are_gated(demo_environment):
    service = demo_environment
    case = _create_case(service)

    with pytest.raises(SupportOperationsInputError):
        service.create_escalation(
            case["case_id"],
            "support",
            reason="Needs review",
            recipient_id="unconfigured-recipient",
        )
    with pytest.raises(SupportOperationsInputError):
        service.create_referral(
            case["case_id"],
            "support",
            reason="Concern",
            category="unapproved",
            contextual_summary="Customer described an unusual event.",
        )

    escalation = service.create_escalation(
        case["case_id"],
        "support",
        reason="Needs review",
        recipient_id="support-supervisor",
    )
    with pytest.raises(PermissionError):
        service.transition_escalation(
            escalation["escalation_id"],
            "support",
            "acknowledged",
            frozenset(),
        )
    assert service.transition_escalation(
        escalation["escalation_id"],
        "support-supervisor",
        "acknowledged",
        frozenset(),
    )["status"] == "acknowledged"


def test_referral_lifecycle_keeps_support_notes_out_of_investigator_view(
    demo_environment,
):
    service = demo_environment
    case = _create_case(service)
    service.add_note(case["case_id"], "support", "Never share this internal note.")
    referral = service.create_referral(
        case["case_id"],
        "support",
        reason="Customer requests review",
        category="suspicious_activity",
        contextual_summary="The customer reported an unexplained contact.",
    )
    referral_id = referral["referral_id"]
    assert service.get_overview("support")["active_referral_count"] == 1

    assert service.get_investigator_referral(referral_id, "investigator")[
        "contextual_summary"
    ]
    service.transition_referral(
        referral_id,
        "investigator",
        event_type="accept",
    )
    service.assign_referral(
        referral_id,
        "investigator",
        "investigator",
        frozenset(),
    )
    service.transition_referral(
        referral_id,
        "investigator",
        event_type="request_information",
        message="Please clarify the reported date.",
    )
    service.respond_to_referral(
        referral_id,
        "support",
        "The customer reported this yesterday.",
    )
    service.transition_referral(
        referral_id,
        "investigator",
        event_type="accept",
    )
    service.transition_referral(
        referral_id,
        "investigator",
        event_type="complete",
    )

    investigator_view = service.get_investigator_referral(referral_id, "investigator")
    assert investigator_view["status"] == "completed"
    assert all("note" not in str(event).lower() for event in investigator_view["history"])
    assert "Never share this internal note." not in repr(investigator_view)
    with pytest.raises(OperationsNotFoundError):
        service.get_investigator_referral(referral_id, "another-investigator")


def test_api_keeps_support_and_investigator_routes_separate(demo_environment):
    support_client = _client()
    investigator_client = _client()
    assert _login(support_client, "support", SUPPORT_PASSWORD).status_code == 200
    assert _login(investigator_client, "admin", ADMIN_PASSWORD).status_code == 200

    created = support_client.post(
        "/api/v1/support/cases",
        headers=_csrf_headers(support_client),
        json={
            "title": "Account access",
            "description": "A customer reports an access issue.",
            "category": "account_access",
            "priority": "normal",
        },
    )
    assert created.status_code == 201
    case_id = created.json()["case_id"]

    assert support_client.get(f"/api/v1/support/cases/{case_id}").status_code == 200
    assert investigator_client.get(f"/api/v1/support/cases/{case_id}").status_code == 403
    assert support_client.get("/api/v1/investigator/referrals").status_code == 403
    assert investigator_client.get(
        "/api/v1/investigator/referrals"
    ).status_code == 200
    denied = demo_environment.store.list_audit_events()
    assert any(event["action"] == "access_denied" for event in denied)


def test_api_rejects_customer_references_and_preserves_case_ownership(
    demo_environment,
):
    support_client = _client()
    assert _login(support_client, "support", SUPPORT_PASSWORD).status_code == 200
    invalid = support_client.post(
        "/api/v1/support/cases",
        headers=_csrf_headers(support_client),
        json={
            "title": "Account access",
            "description": "A customer reports an access issue.",
            "category": "account_access",
            "customer_reference": "C1001",
        },
    )
    assert invalid.status_code == 422

    created = support_client.post(
        "/api/v1/support/cases",
        headers=_csrf_headers(support_client),
        json={
            "title": "Account access",
            "description": "A customer reports an access issue.",
            "category": "account_access",
        },
    )
    assert created.status_code == 201
    assert created.json()["customer_reference"] is None


def test_api_referral_lifecycle_excludes_internal_notes_from_investigators(
    demo_environment,
):
    support_client = _client()
    investigator_client = _client()
    assert _login(support_client, "support", SUPPORT_PASSWORD).status_code == 200
    assert _login(investigator_client, "admin", ADMIN_PASSWORD).status_code == 200

    created = support_client.post(
        "/api/v1/support/cases",
        headers=_csrf_headers(support_client),
        json={
            "title": "Customer concern",
            "description": "A customer reported an unexplained contact.",
            "category": "account_support",
        },
    )
    assert created.status_code == 201
    case_id = created.json()["case_id"]
    note = support_client.post(
        f"/api/v1/support/cases/{case_id}/notes",
        headers=_csrf_headers(support_client),
        json={"content": "Private Support note; do not share."},
    )
    assert note.status_code == 201
    submitted = support_client.post(
        f"/api/v1/support/cases/{case_id}/referrals",
        headers=_csrf_headers(support_client),
        json={
            "reason": "Customer requested review",
            "category": "suspicious_activity",
            "contextual_summary": "The customer described an unexplained contact.",
        },
    )
    assert submitted.status_code == 201
    referral_id = submitted.json()["referral"]["referral_id"]

    queue = investigator_client.get("/api/v1/investigator/referrals")
    assert queue.status_code == 200
    assert queue.json()["referrals"][0]["referral_id"] == referral_id
    assert "Private Support note" not in queue.text

    accepted = investigator_client.post(
        f"/api/v1/investigator/referrals/{referral_id}/accept",
        headers=_csrf_headers(investigator_client),
    )
    assert accepted.status_code == 200
    requested = investigator_client.post(
        f"/api/v1/investigator/referrals/{referral_id}/request-information",
        headers=_csrf_headers(investigator_client),
        json={"reason": "Please confirm the date of the contact."},
    )
    assert requested.status_code == 200
    assert "Private Support note" not in requested.text

    support_referrals = support_client.get(
        f"/api/v1/support/cases/{case_id}/referrals"
    )
    assert support_referrals.status_code == 200
    assert support_referrals.json()["referrals"][0]["latest_information_request"] == (
        "Please confirm the date of the contact."
    )
    response = support_client.post(
        f"/api/v1/support/referrals/{referral_id}/responses",
        headers=_csrf_headers(support_client),
        json={"response": "The customer reports it happened yesterday."},
    )
    assert response.status_code == 200

    refreshed = investigator_client.get(
        f"/api/v1/investigator/referrals/{referral_id}"
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["status"] == "under_review"
    assert "Private Support note" not in refreshed.text
