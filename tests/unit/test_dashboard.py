from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.main import app
from api.security import AuthenticatedPrincipal, get_authenticated_principal
from core.contracts.identity import SecurityContext
from apps.fraud.data.dataset import generate_fraud_dataset
from apps.fraud.data.sqlite_store import SQLiteFraudRepository


def _dashboard_principal():
    scopes = frozenset({
        "fraud:investigator",
        "fraud:customer:*",
        "fraud:dashboard:read",
    })
    return AuthenticatedPrincipal(
        actor_id="investigator",
        security_context=SecurityContext(
            actor_id="investigator",
            roles=("fraud:investigator",),
            claims={
                "subject": "dashboard-test",
                "scopes": tuple(sorted(scopes)),
                "customer_ids": (),
                "global_customer_access": True,
            },
            authentication_method="test-override",
        ),
        scopes=scopes,
    )


def setup_function():
    app.dependency_overrides[get_authenticated_principal] = _dashboard_principal


def teardown_function():
    app.dependency_overrides.clear()


class HealthyGraphSession:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def run(self, _query):
        return self

    def consume(self):
        return None


class HealthyGraph:
    def _session(self):
        return HealthyGraphSession()


class FailingGraph:
    def _session(self):
        raise RuntimeError("graph unavailable")


class StubRealAgent:
    def __init__(self, graph):
        self.knowledge_graph_registry = SimpleNamespace(
            get=lambda name: graph if name == "customer_graph" else None
        )


def initialized_database(path, *, seeded=True):
    repository = SQLiteFraudRepository(path)
    repository.initialize()
    if seeded:
        repository.seed(generate_fraud_dataset())
    return repository


def test_dashboard_aggregates_seeded_sqlite_data_from_supported_fields(tmp_path):
    repository = initialized_database(tmp_path / "fraud data" / "fraud.db")

    overview = repository.dashboard_overview()

    assert overview["metrics"]["alerts_total"] == 12
    assert overview["metrics"]["alerts_open"] == 5
    assert overview["metrics"]["high_severity_open_alerts"] == 4
    assert overview["metrics"]["investigations_closed"] == 1
    assert overview["metrics"]["investigations_in_progress"] == 5
    assert overview["case_severity_distribution"] == {
        "high": 2,
        "medium": 4,
        "low": 0,
    }
    assert len(overview["recent_investigations"]) == 6
    assert overview["recent_investigations"][0]["investigation_id"] == "INV3006"
    assert len(overview["priority_alerts"]) == 4
    assert overview["activity"]
    assert all(point["alerts"] + point["investigations"] > 0 for point in overview["activity"])
    assert all(
        point["date"] in {
            row["created_at"][:10]
            for row in generate_fraud_dataset()["fraud_alerts"]
        } | {
            row["created_at"][:10]
            for row in generate_fraud_dataset()["investigation_events"]
        }
        for point in overview["activity"]
    )


def test_dashboard_aggregates_initialized_empty_database_as_zero_counts(tmp_path):
    repository = initialized_database(tmp_path / "empty.db", seeded=False)

    overview = repository.dashboard_overview()

    assert overview["metrics"] == {
        "alerts_total": 0,
        "alerts_open": 0,
        "high_severity_open_alerts": 0,
        "investigations_closed": 0,
        "investigations_in_progress": 0,
    }
    assert overview["case_severity_distribution"] == {
        "high": 0,
        "medium": 0,
        "low": 0,
    }
    assert overview["activity"] == []
    assert overview["recent_investigations"] == []
    assert overview["priority_alerts"] == []


def test_dashboard_api_reports_healthy_sources_and_typed_data(tmp_path, monkeypatch):
    database = tmp_path / "fraud.db"
    initialized_database(database)
    monkeypatch.setattr(
        "api.main.get_config",
        lambda: SimpleNamespace(sql_database_path=str(database)),
    )
    monkeypatch.setattr(
        "api.main.get_real_agent",
        lambda: StubRealAgent(HealthyGraph()),
    )

    response = TestClient(app).get("/api/v1/dashboard/overview")

    assert response.status_code == 200
    payload = response.json()
    assert payload["data_sources"]["sqlite"]["state"] == "available"
    assert payload["data_sources"]["neo4j"]["state"] == "available"
    assert payload["data_sources"]["investigation_service"]["state"] == "available"
    assert payload["metrics"]["high_severity_open_alerts"] == 4
    assert payload["case_severity_distribution"]["high"] == 2
    assert payload["recent_investigations"][0]["customer_id"] == "C1009"


def test_dashboard_api_reports_partial_availability_without_faking_graph_health(
    tmp_path, monkeypatch
):
    database = tmp_path / "fraud.db"
    initialized_database(database)
    monkeypatch.setattr(
        "api.main.get_config",
        lambda: SimpleNamespace(sql_database_path=str(database)),
    )
    monkeypatch.setattr(
        "api.main.get_real_agent",
        lambda: StubRealAgent(FailingGraph()),
    )

    payload = TestClient(app).get("/api/v1/dashboard/overview").json()

    assert payload["data_sources"]["sqlite"]["state"] == "available"
    assert payload["data_sources"]["neo4j"]["state"] == "unavailable"
    assert payload["data_sources"]["investigation_service"]["state"] == "degraded"
    assert payload["metrics"]["alerts_total"] == 12


def test_dashboard_api_marks_missing_sources_unavailable_or_unknown(tmp_path, monkeypatch):
    missing_database = tmp_path / "missing.db"
    monkeypatch.setattr(
        "api.main.get_config",
        lambda: SimpleNamespace(sql_database_path=str(missing_database)),
    )

    def fail_composition():
        raise RuntimeError("composition did not establish source health")

    monkeypatch.setattr("api.main.get_real_agent", fail_composition)

    response = TestClient(app).get("/api/v1/dashboard/overview")

    assert response.status_code == 200
    payload = response.json()
    assert payload["metrics"]["alerts_total"] is None
    assert payload["case_severity_distribution"] is None
    assert payload["data_sources"]["sqlite"]["state"] == "unavailable"
    assert payload["data_sources"]["neo4j"]["state"] == "unknown"
    assert payload["data_sources"]["investigation_service"]["state"] == "unavailable"
    assert not missing_database.exists()
