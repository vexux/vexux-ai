from types import SimpleNamespace

import pytest

from apps.fraud.data.dataset import generate_fraud_dataset
from apps.fraud.data.sqlite_store import SQLiteFraudRepository
from apps.fraud.investigation import FraudInvestigationService
from apps.fraud.policy import FraudPolicy
from apps.fraud.workflow import FraudInvestigationWorkflow
from apps.fraud.real import (
    close_real_agent,
    create_real_agent,
    managed_real_investigation_service,
    managed_real_investigation_workflow,
)
from core.knowledge.graph_registry import KnowledgeGraphRegistry
from core.knowledge.inmemory_graph import InMemoryKnowledgeGraph
from core.knowledge.neo4j_graph import Neo4jKnowledgeGraph
from core.knowledge.sql_source import SQLKnowledgeSource
from core.knowledge.sqlite_backend import SQLiteBackend
from core.knowledge.registry import KnowledgeSourceRegistry
from agent.execution_manager import ExecutionManager
from core.contracts.execution import AgentContext
from neo4j.exceptions import AuthError


class _Record:
    def single(self):
        return {"count": 1}

    def consume(self):
        return None


class _Session:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def run(self, query, **parameters):
        return _Record()


class _Driver:
    def __init__(self, verify_error=None):
        self.verify_calls = 0
        self.close_calls = 0
        self.verify_error = verify_error

    def verify_connectivity(self):
        self.verify_calls += 1
        if self.verify_error is not None:
            raise self.verify_error

    def session(self, **kwargs):
        return _Session()

    def close(self):
        self.close_calls += 1


def _agent_with_core_graph(driver):
    core_graph = Neo4jKnowledgeGraph(
        uri="bolt://localhost:7687",
        username="neo4j",
        password="test-password",
        driver=driver,
    )
    core_registry = SimpleNamespace(
        get=lambda name: core_graph if name == "neo4j" else None
    )
    return SimpleNamespace(
        knowledge_graph_registry=core_registry,
        planner=SimpleNamespace(
            knowledge_source_registry=KnowledgeSourceRegistry(),
            knowledge_graph_registry=None,
        ),
        resource_router=SimpleNamespace(
            knowledge_graph_registry=None,
            knowledge_source_registry=None,
        ),
        execution_manager=SimpleNamespace(
            knowledge_graph_registry=None,
            knowledge_source_registry=None,
            graph_result_processor=None,
            knowledge_decision=None,
            policy=None,
        ),
        workflow_registry=SimpleNamespace(register=lambda workflow: None),
        policy=None,
    )


def _agent_with_real_graphs(driver, workflow=None):
    class _Graph:
        _driver = driver

        def close(self):
            driver.close()

    graph = _Graph()
    graphs = SimpleNamespace(
        get=lambda name: graph if name in {"customer_graph", "fraud_graph"} else None
    )
    return SimpleNamespace(
        knowledge_graph_registry=graphs,
        execution_manager=SimpleNamespace(
            knowledge_source_registry=KnowledgeSourceRegistry()
        ),
        policy=object(),
        workflow_registry=SimpleNamespace(
            get=lambda name: workflow
            if name == "fraud_investigation"
            else (_ for _ in ()).throw(KeyError(name))
        ),
    )


def test_real_composition_wires_sqlite_and_shared_neo4j_driver_without_mysql(
    monkeypatch, tmp_path
):
    from apps.fraud import real

    database = tmp_path / "fraud.db"
    repository = SQLiteFraudRepository(database)
    repository.initialize()
    repository.seed(generate_fraud_dataset())
    driver = _Driver()
    agent = _agent_with_core_graph(driver)
    monkeypatch.setattr(real, "get_config", lambda: SimpleNamespace(
        neo4j_uri="bolt://localhost:7687",
        neo4j_username="neo4j",
        neo4j_password="local-test-password",
        neo4j_database="neo4j",
        neo4j_graph_name="neo4j",
        sql_database_path=str(database),
    ))
    monkeypatch.setattr(real.core_composition, "create_agent", lambda **kwargs: agent)

    composed = create_real_agent()

    assert composed is agent
    assert driver.verify_calls == 1
    assert composed.knowledge_graph_registry.get("customer_graph")._driver is driver
    assert composed.knowledge_graph_registry.get("fraud_graph")._driver is driver
    assert {
        type(graph)
        for graph in (
            composed.knowledge_graph_registry.get("customer_graph"),
            composed.knowledge_graph_registry.get("fraud_graph"),
        )
    } == {Neo4jKnowledgeGraph}
    assert {
        item["name"] for item in composed.knowledge_graph_registry.describe_graphs()
    } == {"customer_graph", "fraud_graph"}
    source = composed.execution_manager.knowledge_source_registry.get("business_db")
    assert source.backend.database_path == str(database)
    assert composed.planner.knowledge_source_registry is composed.execution_manager.knowledge_source_registry
    assert composed.planner.knowledge_graph_registry is composed.knowledge_graph_registry

    close_real_agent(composed)
    assert driver.close_calls == 1


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("Neo4j connection refused"),
        AuthError("Neo4j authentication failed"),
    ],
)
def test_real_composition_fails_closed_with_actionable_neo4j_startup_error(
    monkeypatch, tmp_path, failure
):
    from apps.fraud import real

    database = tmp_path / "fraud.db"
    repository = SQLiteFraudRepository(database)
    repository.initialize()
    repository.seed(generate_fraud_dataset())
    driver = _Driver(verify_error=failure)
    agent = _agent_with_core_graph(driver)
    monkeypatch.setattr(real, "get_config", lambda: SimpleNamespace(
        neo4j_uri="bolt://neo4j.internal:7687",
        neo4j_username="neo4j",
        neo4j_password="test-password",
        neo4j_database="neo4j",
        neo4j_graph_name="neo4j",
        sql_database_path=str(database),
    ))
    monkeypatch.setattr(real.core_composition, "create_agent", lambda **kwargs: agent)

    with pytest.raises(RuntimeError, match="Neo4j graph service") as exc_info:
        create_real_agent()

    assert "DBMS availability" in str(exc_info.value)
    assert "username" in str(exc_info.value)
    assert "test-password" not in str(exc_info.value)
    assert driver.verify_calls == 1
    assert driver.close_calls == 1


def test_real_composition_rejects_an_in_memory_graph_without_fallback(
    monkeypatch, tmp_path
):
    from apps.fraud import real

    database = tmp_path / "fraud.db"
    repository = SQLiteFraudRepository(database)
    repository.initialize()
    repository.seed(generate_fraud_dataset())
    graph = InMemoryKnowledgeGraph()
    graph.name = "neo4j"
    agent = _agent_with_core_graph(_Driver())
    agent.knowledge_graph_registry = SimpleNamespace(get=lambda _name: graph)
    monkeypatch.setattr(real, "get_config", lambda: SimpleNamespace(
        neo4j_uri="bolt://localhost:7687",
        neo4j_username="neo4j",
        neo4j_password="test-password",
        neo4j_database="neo4j",
        neo4j_graph_name="neo4j",
        sql_database_path=str(database),
    ))
    monkeypatch.setattr(real.core_composition, "create_agent", lambda **kwargs: agent)

    with pytest.raises(RuntimeError, match="never uses an in-memory fallback"):
        create_real_agent()


class _InvestigationGraph:
    def __init__(self, name, *, failing_operation=None):
        self.name = name
        self.aliases = ()
        self.failing_operation = failing_operation

    def get_node(self, node_id):
        if self.failing_operation == "get_node":
            raise RuntimeError("Neo4j query failed.")
        return {
            "id": node_id,
            "label": "Customer",
            "properties": {"name": "Alice Smith"},
        }

    def get_neighbors(self, node_id, direction="outgoing"):
        if self.failing_operation == "get_neighbors":
            raise RuntimeError("Neo4j query failed.")
        return []


def _real_service_with_resources(database, *, failing_graph=None):
    graphs = KnowledgeGraphRegistry()
    for name in ("customer_graph", "fraud_graph"):
        graphs.register(
            _InvestigationGraph(
                name,
                failing_operation=(
                    "get_neighbors" if failing_graph == name else None
                ),
            )
        )
    source_registry = KnowledgeSourceRegistry()
    source = SQLKnowledgeSource(SQLiteBackend(str(database)))
    source.name = "business_db"
    source_registry.register(source)
    service = FraudInvestigationService(
        graphs,
        source_registry,
        FraudPolicy(),
        fail_closed_graph_evidence=True,
    )
    return service, graphs, source_registry


@pytest.mark.parametrize("failing_graph", ["customer_graph", "fraud_graph"])
def test_real_investigation_returns_partial_when_neo4j_fails_during_query(
    tmp_path, failing_graph
):
    database = tmp_path / "fraud.db"
    repository = SQLiteFraudRepository(database)
    repository.initialize()
    repository.seed(generate_fraud_dataset())
    service, _, _ = _real_service_with_resources(
        database,
        failing_graph=failing_graph,
    )

    result = service.investigate("C1001", actor="investigator")

    assert result.status == "partial"
    assert result.risk_assessment is None
    assert result.evidence_availability["sqlite"] == "available"
    assert result.evidence_availability["neo4j"][failing_graph] == "unavailable"
    assert failing_graph in result.unavailable_resources
    assert result.metadata["transaction_count"] == 5
    assert "Risk: HIGH" not in result.to_user_text()
    assert "No final risk classification" in result.to_query_text("risk score")


def test_successful_real_investigation_requires_sqlite_and_both_graphs(tmp_path):
    database = tmp_path / "fraud.db"
    repository = SQLiteFraudRepository(database)
    repository.initialize()
    repository.seed(generate_fraud_dataset())
    service, _, _ = _real_service_with_resources(database)

    result = service.investigate("C1001", actor="investigator")

    assert result.status == "complete"
    assert result.risk_assessment == "high"
    assert result.evidence_availability == {
        "sqlite": "available",
        "neo4j": {
            "customer_graph": "available",
            "fraud_graph": "available",
        },
    }


def test_real_workflow_returns_partial_without_scoring_when_graph_fails(tmp_path):
    database = tmp_path / "fraud.db"
    repository = SQLiteFraudRepository(database)
    repository.initialize()
    repository.seed(generate_fraud_dataset())
    service, graphs, sources = _real_service_with_resources(
        database,
        failing_graph="fraud_graph",
    )
    manager = ExecutionManager(
        knowledge_graph_registry=graphs,
        knowledge_source_registry=sources,
        policy=service.policy,
    )
    workflow = FraudInvestigationWorkflow(
        investigation_service=service,
        execution_manager=manager,
    )

    result = workflow.execute(
        {"query_kind": "investigation", "customer_id": "C1001"},
        AgentContext(request_id="partial-real-investigation", user_id="investigator"),
    )

    assert result.status == "partial"
    assert result.risk_assessment is None
    assert result.evidence_availability["sqlite"] == "available"
    assert result.evidence_availability["neo4j"]["fraud_graph"] == "unavailable"
    assert result.metadata["transaction_count"] == 5


def test_real_composition_refuses_unseeded_sqlite_without_creating_data(
    monkeypatch, tmp_path
):
    from apps.fraud import real

    database = tmp_path / "not-seeded.db"
    repository = SQLiteFraudRepository(database)
    repository.initialize()
    monkeypatch.setattr(real, "get_config", lambda: SimpleNamespace(
        neo4j_uri="bolt://localhost:7687",
        neo4j_username="neo4j",
        neo4j_password="local-test-password",
        neo4j_database="neo4j",
        neo4j_graph_name="neo4j",
        sql_database_path=str(database),
    ))
    monkeypatch.setattr(
        real.core_composition,
        "create_agent",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("must not compose")),
    )

    try:
        create_real_agent()
    except RuntimeError as exc:
        assert "canonical SQLite fraud dataset" in str(exc)
    else:
        raise AssertionError("Expected real composition to reject an unseeded database.")

    assert repository.counts()["customers"] == 0


@pytest.mark.parametrize(
    ("managed_helper", "expected_type"),
    [
        (managed_real_investigation_service, "service"),
        (managed_real_investigation_workflow, "workflow"),
    ],
)
@pytest.mark.parametrize("raise_in_body", [False, True])
def test_managed_real_helpers_close_shared_driver_once(
    monkeypatch, managed_helper, expected_type, raise_in_body
):
    from apps.fraud import real

    driver = _Driver()
    workflow = object()
    agent = _agent_with_real_graphs(driver, workflow=workflow)
    monkeypatch.setattr(real, "create_real_agent", lambda: agent)

    if raise_in_body:
        with pytest.raises(RuntimeError, match="caller failed"):
            with managed_helper() as resource:
                if expected_type == "workflow":
                    assert resource is workflow
                else:
                    assert isinstance(resource, FraudInvestigationService)
                raise RuntimeError("caller failed")
    else:
        with managed_helper() as resource:
            if expected_type == "workflow":
                assert resource is workflow
            else:
                assert isinstance(resource, FraudInvestigationService)

    assert driver.close_calls == 1


@pytest.mark.parametrize(
    ("managed_helper", "patch_target"),
    [
        (managed_real_investigation_service, "FraudInvestigationService"),
        (managed_real_investigation_workflow, "workflow_registry"),
    ],
)
def test_managed_real_helpers_close_driver_when_resource_construction_fails(
    monkeypatch, managed_helper, patch_target
):
    from apps.fraud import real

    driver = _Driver()
    agent = _agent_with_real_graphs(driver, workflow=object())
    monkeypatch.setattr(real, "create_real_agent", lambda: agent)

    if patch_target == "FraudInvestigationService":
        monkeypatch.setattr(
            real,
            patch_target,
            lambda **kwargs: (_ for _ in ()).throw(RuntimeError("construction failed")),
        )
    else:
        agent.workflow_registry.get = lambda name: (_ for _ in ()).throw(
            RuntimeError("workflow lookup failed")
        )

    with pytest.raises(RuntimeError):
        with managed_helper():
            pytest.fail("resource construction unexpectedly succeeded")

    assert driver.close_calls == 1
