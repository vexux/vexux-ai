from dataclasses import dataclass
import logging

import pytest
from fastapi.testclient import TestClient

from api.main import app, get_real_agent
import api.main as api_main
from api.security import (
    AuthenticatedPrincipal,
    get_authenticated_principal,
    get_investigator_principal,
)
from core.contracts.identity import SecurityContext
from core.contracts.observation import Observation
from core.contracts.response import AgentResponse


@dataclass
class FakeAgent:
    response: AgentResponse
    calls: list

    def run(self, query, session_id=None, user_id=None):
        self.calls.append({
            "query": query,
            "session_id": session_id,
            "user_id": user_id,
        })
        return self.response


def client_for(response, monkeypatch):
    fake = FakeAgent(response=response, calls=[])
    monkeypatch.setattr(api_main, "get_agent", lambda: fake)
    return TestClient(app), fake


def _test_principal(actor_id="investigator"):
    role_scope = (
        "fraud:investigator"
        if actor_id == "investigator"
        else "fraud:support"
    )
    scopes = frozenset({
        role_scope,
        "fraud:customer:*",
        "fraud:dashboard:read",
        "fraud:audit:read",
    })
    return AuthenticatedPrincipal(
        actor_id=actor_id,
        security_context=SecurityContext(
            actor_id=actor_id,
            roles=(role_scope,),
            claims={
                "subject": "test-user",
                "scopes": tuple(sorted(scopes)),
                "customer_ids": (),
                "global_customer_access": True,
            },
            authentication_method="test-override",
        ),
        scopes=scopes,
    )


def setup_function():
    app.dependency_overrides[get_authenticated_principal] = _test_principal


def teardown_function():
    app.dependency_overrides.clear()


def test_successful_request_response_structure(monkeypatch):
    client, fake = client_for(AgentResponse(
        success=True,
        output="hello",
        trace=[],
        metadata={"request_id": "request-1", "session_id": None},
    ), monkeypatch)

    response = client.post(
        "/api/v1/agent/run",
        json={"query": "Hello"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "request_id": "request-1",
        "session_id": None,
        "user_id": "investigator",
        "success": True,
        "output": "hello",
        "error": None,
        "trace": [],
    }
    assert fake.calls == [{
        "query": "Hello",
        "session_id": None,
        "user_id": "investigator",
    }]


def test_retrieval_request(monkeypatch):
    client, fake = client_for(AgentResponse(
        success=True,
        output={"query": "EC2", "results": [], "context_found": True},
        metadata={"request_id": "request-rag", "session_id": "session-a"},
    ), monkeypatch)

    response = client.post(
        "/api/v1/agent/run",
        json={"query": "What is EC2?", "session_id": "session-a"},
    )

    assert response.status_code == 200
    assert response.json()["output"]["context_found"] is True
    assert fake.calls[0]["session_id"].endswith(":session-a")


def test_tool_request(monkeypatch):
    client, _ = client_for(AgentResponse(
        success=True,
        output=168,
        metadata={"request_id": "request-tool"},
    ), monkeypatch)

    response = client.post(
        "/api/v1/agent/run",
        json={"query": "Calculate 24 * 7"},
    )

    assert response.status_code == 200
    assert response.json()["output"] == 168


def test_multi_task_request_exposes_trace(monkeypatch):
    trace = [
        Observation(
            success=True,
            output="EC2 context",
            summary="retrieval complete",
            task_id="task-1",
        ),
        Observation(
            success=True,
            output=168,
            summary="calculation complete",
            task_id="task-2",
        ),
    ]
    client, _ = client_for(AgentResponse(
        success=True,
        output="EC2 context and 168",
        trace=trace,
        metadata={"request_id": "request-multi"},
    ), monkeypatch)

    response = client.post(
        "/api/v1/agent/run",
        json={"query": "What is EC2 and calculate 24 * 7"},
    )

    assert response.status_code == 200
    assert [item["task_id"] for item in response.json()["trace"]] == [
        "task-1",
        "task-2",
    ]


def test_invalid_request_is_controlled(monkeypatch):
    client, fake = client_for(AgentResponse(success=True), monkeypatch)

    response = client.post(
        "/api/v1/agent/run",
        json={"query": ""},
    )

    assert response.status_code == 422
    assert fake.calls == []


def test_execution_failure_is_exposed_without_stack_trace(monkeypatch):
    client, _ = client_for(AgentResponse(
        success=False,
        error="Agent could not complete the request.",
        trace=[],
        metadata={"request_id": "request-failure"},
    ), monkeypatch)

    response = client.post(
        "/api/v1/agent/run",
        json={"query": "Calculate invalid"},
    )

    assert response.status_code == 200
    assert response.json()["success"] is False
    assert response.json()["error"] == "Agent could not complete the request."
    assert "Traceback" not in response.text


@pytest.mark.parametrize(
    ("query", "failure_category"),
    [
        (
            "How can a person develop a scalable product in Python?",
            "unsupported_query",
        ),
        ("Investigate this customer", "missing_customer"),
        ("Analyze fraud", "clarification_required"),
    ],
)
def test_query_classifier_prevents_model_routing_for_unsupported_or_ambiguous(
    monkeypatch,
    query,
    failure_category,
):
    def unexpected_agent_initialization():
        raise AssertionError("Classifier preflight must not initialize the agent.")

    monkeypatch.setattr(api_main, "get_real_agent", unexpected_agent_initialization)
    client = TestClient(app)

    response = client.post(
        "/api/v1/fraud/investigate",
        json={"query": query},
    )

    assert response.status_code == 200
    assert response.json()["success"] is False
    assert response.json()["metadata"]["failure_category"] == failure_category
    failure = response.json()["failure"]
    assert failure["category"] == failure_category
    assert failure["request_id"] == response.json()["request_id"]
    assert isinstance(failure["message"], str)
    assert isinstance(failure["retryable"], bool)


def test_support_unsupported_query_receives_role_specific_guidance(monkeypatch):
    def unexpected_agent_initialization():
        raise AssertionError("Unsupported queries must not initialize the agent.")

    monkeypatch.setattr(api_main, "get_real_agent", unexpected_agent_initialization)
    app.dependency_overrides[get_investigator_principal] = lambda: _test_principal(
        "support"
    )
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "How can I build a scalable product in Python?"},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["failure"]["category"] == "unsupported_query"
    assert "Support access is limited" in body["failure"]["message"]


def test_admin_unsupported_query_lists_supported_capabilities(monkeypatch):
    def unexpected_agent_initialization():
        raise AssertionError("Unsupported queries must not initialize the agent.")

    monkeypatch.setattr(api_main, "get_real_agent", unexpected_agent_initialization)
    app.dependency_overrides[get_investigator_principal] = lambda: _test_principal(
        "investigator"
    )
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "How can I build a scalable product in Python?"},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["failure"]["category"] == "unsupported_query"
    for capability in (
        "fraud investigations",
        "customer activity",
        "suspicious transaction analysis",
        "alerts",
        "connected-entity evidence",
        "risk assessments",
        "fraud investigation policies",
    ):
        assert capability in body["failure"]["message"]


def test_failed_agent_observation_does_not_expose_technical_error_details():
    serialized = api_main._serialize_agent_observations([
        Observation(
            success=False,
            error="private database connection and local file path",
            metadata={"failure_category": "infrastructure"},
        )
    ])

    assert serialized[0]["error"] == (
        "The investigation could not be completed because a required data "
        "source is unavailable."
    )
    assert "private database connection" not in str(serialized)


def test_response_generation_failure_is_structured_and_hides_provider_metadata(
    monkeypatch,
):
    from core.contracts.execution import Plan, Task

    class StubWorkflow:
        def plan_query(self, query, customer_id=None):
            return Plan(tasks=[
                Task(
                    id="policy-retrieval",
                    description="Retrieve policy guidance",
                    input={},
                    metadata={"capability": "retrieval"},
                )
            ])

    class StubRegistry:
        def get(self, name):
            return StubWorkflow()

    class StubRealAgent:
        workflow_registry = StubRegistry()

        def run(self, query, **kwargs):
            return AgentResponse(
                success=False,
                error="provider endpoint and model implementation details",
                metadata={
                    "response_error": {
                        "code": "provider_unavailable",
                        "provider": "internal-provider",
                    }
                },
            )

    monkeypatch.setattr(api_main, "get_real_agent", lambda: StubRealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Explain the fraud investigation policy."},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["success"] is False
    assert body["failure"]["category"] == "provider_unavailable"
    assert body["failure"]["request_id"] == body["request_id"]
    assert body["failure"]["retryable"] is True
    assert body["error"] == (
        "Response generation is temporarily unavailable. Please try again."
    )
    assert "response_error" not in body["metadata"]
    assert "internal-provider" not in response.text
    assert body["metadata"]["rag_references_safe"] is False


def test_provider_initialization_failure_uses_safe_provider_category(monkeypatch):
    from core.model_gateway.gateway import ModelProviderError

    def failed_initialization():
        raise ModelProviderError("private-provider-name", "ImportError")

    monkeypatch.setattr(api_main, "get_real_agent", failed_initialization)
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Explain the fraud investigation policy."},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["success"] is False
    assert body["failure"]["category"] == "provider_unavailable"
    assert body["failure"]["request_id"] == body["request_id"]
    assert body["failure"]["retryable"] is True
    assert "private-provider-name" not in response.text


def test_synthesis_failure_preserves_deterministic_investigation_report(monkeypatch):
    from apps.fraud.domain import Customer, InvestigationResult
    from core.contracts.execution import Task

    class StubWorkflow:
        def plan_query(self, query, customer_id=None):
            return Task(
                id="risk-explanation",
                description="Explain the deterministic risk assessment",
                input={
                    "query": query,
                    "query_kind": "risk_explanation",
                    "customer_id": customer_id or "C1001",
                },
                metadata={
                    "capability": "workflow",
                    "workflow": "fraud_investigation",
                },
            )

    class StubRegistry:
        def get(self, _name):
            return StubWorkflow()

    class StubRealAgent:
        workflow_registry = StubRegistry()

        def run(self, _query, **_kwargs):
            return AgentResponse(
                success=False,
                error="private model endpoint details",
                trace=[
                    Observation(
                        success=True,
                        output=InvestigationResult(
                            Customer("C1001", "Alice Smith"),
                            risk_assessment="high",
                        ),
                        metadata={"capability": "workflow"},
                    )
                ],
                metadata={
                    "failure_category": "response_generation_failed",
                    "response_error": {"code": "response_generation_failed"},
                },
            )

    monkeypatch.setattr(api_main, "get_real_agent", lambda: StubRealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Why is C1001 high risk?"},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["success"] is False
    assert body["failure"]["category"] == "response_generation_failed"
    assert body["investigation"]["summary"]["risk_assessment"] == "high"
    assert body["investigation"]["deterministic_assessment"] is True
    assert body["metadata"]["rag_references_safe"] is False
    assert body["rag_references"] == []
    assert body["rag_retrieval"]["references"] == []
    assert "private model endpoint" not in response.text


def test_session_and_user_id_propagation(monkeypatch):
    client, fake = client_for(AgentResponse(
        success=True,
        output="ok",
        metadata={
            "request_id": "request-session",
            "session_id": "session-a",
            "user_id": "user-a",
        },
    ), monkeypatch)

    response = client.post(
        "/api/v1/agent/run",
        json={
            "query": "Follow up",
            "session_id": "session-a",
            "user_id": "user-a",
        },
    )

    assert response.status_code == 200
    assert response.json()["session_id"] == "session-a"
    assert response.json()["user_id"] == "investigator"
    assert fake.calls[0]["query"] == "Follow up"
    assert fake.calls[0]["session_id"].endswith(":session-a")
    assert fake.calls[0]["user_id"] == "investigator"


def test_request_body_cannot_select_authenticated_actor(monkeypatch):
    app.dependency_overrides[get_authenticated_principal] = lambda: _test_principal(
        "investigator"
    )
    client, fake = client_for(AgentResponse(
        success=True,
        output="ok",
        metadata={"request_id": "request-actor"},
    ), monkeypatch)

    response = client.post(
        "/api/v1/agent/run",
        json={
            "query": "Hello",
            "user_id": "support_user",
        },
    )

    assert response.status_code == 200
    assert fake.calls[0]["user_id"] == "investigator"
    assert response.json()["user_id"] == "investigator"


def test_unhandled_agent_exception_is_generic_500(monkeypatch):
    class ExplodingAgent:
        def run(self, *args, **kwargs):
            raise RuntimeError("secret internal detail")

    monkeypatch.setattr(api_main, "get_agent", lambda: ExplodingAgent())
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post(
        "/api/v1/agent/run",
        json={"query": "Hello"},
    )

    assert response.status_code == 500
    assert response.json() == {"detail": "Agent execution failed."}
    assert "secret internal detail" not in response.text


def test_agent_logs_structured_task_observability(caplog):
    from agent.agent import Agent
    from agent.decision import DecisionMaker
    from agent.execution_manager import ExecutionManager
    from agent.observer import Observer
    from agent.planner import Planner
    from agent.response_synthesizer import ResponseSynthesizer
    from core.context.context_manager import ContextManager
    from core.tools.registry import ToolRegistry

    class Gateway:
        def generate(self, prompt, **kwargs):
            return '{"tasks": [{"id": "task-1", "description": "answer", "capability": "model", "input": {"query": "Hello"}}]}' if "planning component" in prompt else "ok"

    gateway = Gateway()
    agent = Agent(
        execution_manager=ExecutionManager(model_gateway=gateway),
        planner=Planner(gateway, ToolRegistry()),
        observer=Observer(),
        decision_maker=DecisionMaker(),
        context_manager=ContextManager(),
        response_synthesizer=ResponseSynthesizer(gateway),
    )

    with caplog.at_level(logging.INFO, logger="agent.agent"):
        result = agent.run("Hello", session_id="session-log")

    assert result.success is True
    record = next(item for item in caplog.records if item.message == "agent.task.execution")
    assert record.request_id
    assert record.session_id == "session-log"
    assert record.task_id == "task-1"
    assert record.capability == "model"
    assert record.execution_success is True
    assert record.execution_duration_ms >= 0


def test_fraud_investigation_endpoint_uses_registered_real_workflow(monkeypatch):
    class StubWorkflow:
        def execute(self, workflow_input, context):
            from apps.fraud.domain import Customer, InvestigationResult
            return InvestigationResult(
                subject=Customer("C1001", "Alice Smith", "high"),
                findings=["2 open high-severity fraud alerts are associated with the customer."],
                risk_assessment="high",
                contributing_signals=["open_high_severity_alerts"],
                resources_consulted=["customer_graph", "fraud_graph", "business_db"],
            )

    class StubRegistry:
        def get(self, name):
            assert name == "fraud_investigation"
            return StubWorkflow()

    class StubRealAgent:
        workflow_registry = StubRegistry()

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: StubRealAgent())
    try:
        response = TestClient(app).post(
            "/api/v1/fraud/investigate",
            json={"query": "Investigate C1001", "session_id": "session-fraud", "user_id": "investigator"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        assert body["session_id"] == "session-fraud"
        assert body["investigation"]["summary"]["customer_id"] == "C1001"
        assert body["investigation"]["summary"]["risk_assessment"] == "high"
        assert body["investigation"]["deterministic_assessment"] is True
        assert body["investigation"]["narrative"]["deterministic_assessment"] is True
        outcome = body["investigation"]["activity"][-1]
        assert outcome["event_type"] == "request_completed"
        assert outcome["status"] == "completed"
        assert outcome["stage"] == "Request outcome"
        assert body["metadata"]["workflow"] == "fraud_investigation"
    finally:
        app.dependency_overrides.clear()


def test_fraud_investigation_endpoint_aggregates_multiple_customers(monkeypatch):
    class StubWorkflow:
        def execute(self, workflow_input, context):
            from apps.fraud.domain import (
                Customer,
                FraudAggregateInvestigationResult,
                InvestigationResult,
            )
            customer_ids = workflow_input["customer_ids"]
            results = [
                InvestigationResult(
                    subject=Customer(customer_id, f"Customer {customer_id}"),
                    findings=[f"Recorded finding for {customer_id}"],
                    risk_assessment="medium",
                    contributing_signals=["active_investigation"],
                    resources_consulted=["customer_graph", "fraud_graph", "business_db"],
                )
                for customer_id in customer_ids
            ]
            return FraudAggregateInvestigationResult(
                requested_entities=customer_ids,
                resolved_entities=customer_ids,
                unresolved_entities=[],
                results=results,
            )

    class StubRegistry:
        def get(self, name):
            assert name == "fraud_investigation"
            return StubWorkflow()

    class StubRealAgent:
        workflow_registry = StubRegistry()

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: StubRealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate C1001, C1002, and C2001", "session_id": "multi", "user_id": "investigator"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["aggregate_investigation"]["requested_entities"] == ["C1001", "C1002", "C2001"]
    assert body["aggregate_investigation"]["resolved_entities"] == ["C1001", "C1002", "C2001"]
    assert body["aggregate_investigation"]["unresolved_entities"] == []
    assert len(body["aggregate_investigation"]["entity_results"]) == 3


def _make_actual_multi_entity_workflow(*, fail_graph_customer=None):
    from decimal import Decimal

    from agent.execution_manager import ExecutionManager
    from apps.fraud.investigation import FraudInvestigationService
    from apps.fraud.policy import FraudPolicy
    from apps.fraud.workflow import FraudInvestigationWorkflow
    from core.knowledge.graph_registry import KnowledgeGraphRegistry
    from core.knowledge.inmemory_graph import InMemoryKnowledgeGraph
    from core.knowledge.registry import KnowledgeSourceRegistry
    from core.knowledge.resource_router import ResourceRouter

    customer_ids = ("C1001", "C1002", "C2001")
    graphs = KnowledgeGraphRegistry()
    customer_graph = InMemoryKnowledgeGraph()
    customer_graph.name = "customer_graph"
    fraud_graph = InMemoryKnowledgeGraph()
    fraud_graph.name = "fraud_graph"
    for customer_id in customer_ids:
        customer_graph.add_node(
            customer_id,
            label="Customer",
            properties={"name": f"Customer {customer_id}"},
        )
        fraud_graph.add_node(customer_id, label="Customer")
    graphs.register(customer_graph)
    graphs.register(fraud_graph)

    original_get_neighbors = fraud_graph.get_neighbors

    def get_neighbors(node_id, direction="both"):
        if node_id == fail_graph_customer:
            raise RuntimeError("Neo4j graph unavailable")
        return original_get_neighbors(node_id, direction=direction)

    fraud_graph.get_neighbors = get_neighbors

    class CustomerScopedSource:
        name = "business_db"
        description = "Customer-scoped test business database"
        capabilities = ["structured_query"]

        def retrieve(self, query, k=None, parameters=None):
            _ = (k, query)
            customer_id = parameters[0]
            suffix = customer_id[1:]
            transactions = [
                {
                    "transaction_id": f"T{suffix}01",
                    "customer_id": customer_id,
                    "amount": Decimal("1200") if customer_id != "C1002" else Decimal("25"),
                    "status": "approved",
                },
                *(
                    [{
                        "transaction_id": f"T{suffix}02",
                        "customer_id": customer_id,
                        "amount": Decimal("1100"),
                        "status": "approved",
                    }]
                    if customer_id != "C1002"
                    else []
                ),
            ]
            if "FROM transactions" in query:
                return transactions
            if "FROM fraud_alerts" in query:
                return []
            if "FROM investigations" in query:
                return []
            raise AssertionError(f"Unexpected query: {query}")

    sources = KnowledgeSourceRegistry()
    sources.register(CustomerScopedSource())
    policy = FraudPolicy()
    manager = ExecutionManager(
        knowledge_source_registry=sources,
        knowledge_graph_registry=graphs,
        policy=policy,
    )
    service = FraudInvestigationService(
        graphs,
        sources,
        policy,
        fail_closed_graph_evidence=fail_graph_customer is not None,
    )
    return FraudInvestigationWorkflow(
        service,
        manager,
        ResourceRouter(sources, graphs),
    )


@pytest.mark.parametrize(
    ("query", "requested", "expected_run_count"),
    [
        ("Investigate C1001 and C1002", ["C1001", "C1002"], 2),
        ("Investigate C1001, C1002, and C2001", ["C1001", "C1002", "C2001"], 3),
    ],
)
def test_api_multi_entity_uses_actual_workflow_once_and_preserves_entity_evidence(
    monkeypatch, query, requested, expected_run_count
):
    from apps.fraud.workflow import FraudInvestigationWorkflow

    workflow = _make_actual_multi_entity_workflow()
    run_calls = []
    execute_calls = []
    original_run = workflow.run
    original_execute = workflow.execute

    def counted_run(customer_id, *args, **kwargs):
        run_calls.append(customer_id)
        return original_run(customer_id, *args, **kwargs)

    def counted_execute(workflow_input, context):
        execute_calls.append(list(workflow_input["customer_ids"]))
        return original_execute(workflow_input, context)

    workflow.run = counted_run
    workflow.execute = counted_execute

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()
        planner = None

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": query, "session_id": f"actual-multi-{expected_run_count}", "user_id": "investigator"},
    )

    assert response.status_code == 200
    body = response.json()
    aggregate = body["aggregate_investigation"]
    assert aggregate["requested_entities"] == requested
    assert aggregate["resolved_entities"] == requested
    assert aggregate["unresolved_entities"] == []
    assert len(aggregate["entity_results"]) == expected_run_count
    assert execute_calls == [requested]
    assert len(run_calls) == expected_run_count
    assert run_calls == requested
    assert [item["summary"]["customer_id"] for item in aggregate["entity_results"]] == requested
    for entity_report in aggregate["entity_results"]:
        entity_id = entity_report["summary"]["customer_id"]
        rows = entity_report["sqlite"]["transactions"]
        assert rows
        assert {row["customer_id"] for row in rows} == {entity_id}
        assert entity_report["summary"]["customer_id"] == entity_id


def test_actual_workflow_marks_missing_entity_unresolved_without_contamination(monkeypatch):
    workflow = _make_actual_multi_entity_workflow()
    run_calls = []
    original_run = workflow.run

    def counted_run(customer_id, *args, **kwargs):
        run_calls.append(customer_id)
        return original_run(customer_id, *args, **kwargs)

    workflow.run = counted_run

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()
        planner = None

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate C1001 and C9999", "session_id": "actual-missing", "user_id": "investigator"},
    )

    body = response.json()
    aggregate = body["aggregate_investigation"]
    assert body["success"] is False
    assert aggregate["requested_entities"] == ["C1001", "C9999"]
    assert aggregate["resolved_entities"] == ["C1001"]
    assert aggregate["unresolved_entities"] == ["C9999"]
    assert [item["summary"]["customer_id"] for item in aggregate["entity_results"]] == ["C1001"]
    assert {row["customer_id"] for row in aggregate["entity_results"][0]["sqlite"]["transactions"]} == {"C1001"}
    assert run_calls == ["C1001", "C9999"]


def test_actual_workflow_preserves_single_customer_api_contract(monkeypatch):
    workflow = _make_actual_multi_entity_workflow()
    run_calls = []
    original_run = workflow.run

    def counted_run(customer_id, *args, **kwargs):
        run_calls.append(customer_id)
        return original_run(customer_id, *args, **kwargs)

    workflow.run = counted_run

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()
        planner = None

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate C1001", "session_id": "actual-single", "user_id": "investigator"},
    )

    body = response.json()
    assert body["success"] is True
    assert body["aggregate_investigation"] is None
    assert body["investigation"]["summary"]["customer_id"] == "C1001"
    assert run_calls == ["C1001"]


def test_targeted_device_count_uses_one_workflow_execution_without_investigation(
    monkeypatch,
):
    from core.contracts.execution import AgentContext

    workflow = _make_actual_multi_entity_workflow()
    execute_calls = []
    run_calls = []
    original_execute = workflow.execute
    original_run = workflow.run

    def counted_execute(workflow_input, context):
        execute_calls.append(workflow_input["query_kind"])
        return original_execute(workflow_input, context)

    def counted_run(customer_id, *args, **kwargs):
        run_calls.append(customer_id)
        return original_run(customer_id, *args, **kwargs)

    workflow.execute = counted_execute
    workflow.run = counted_run

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()
        planner = None

        def run(self, query, session_id=None, user_id=None, request_id=None):
            task = workflow.plan_query(query)
            result = workflow.execute(
                task.input,
                AgentContext(
                    request_id=request_id,
                    session_id=session_id,
                    user_id=user_id,
                ),
            )
            return AgentResponse(
                success=True,
                output="No connected devices were found.",
                trace=[
                    Observation(
                        success=True,
                        output=result,
                        metadata={"capability": "workflow"},
                    )
                ],
                metadata={"request_id": request_id},
            )

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={
            "query": "How many devices is C1001 connected to?",
            "session_id": "targeted-device-count",
            "user_id": "investigator",
        },
    )

    body = response.json()
    assert body["success"] is True
    assert body["metadata"]["intent"] == "device_count"
    assert body["output"] == "No connected devices were found."
    assert body["metadata"]["structured_result"]["calculation"]["value"] == 0
    assert body["metadata"]["structured_result"]["records"] == []
    assert execute_calls == ["device_count"]
    assert run_calls == []


def test_targeted_risk_assessment_returns_deterministic_result_without_report(
    monkeypatch,
):
    from core.contracts.execution import AgentContext

    workflow = _make_actual_multi_entity_workflow()
    execute_calls = []
    run_calls = []
    original_execute = workflow.execute
    original_run = workflow.run

    def counted_execute(workflow_input, context):
        execute_calls.append(workflow_input["query_kind"])
        return original_execute(workflow_input, context)

    def counted_run(customer_id, *args, **kwargs):
        run_calls.append(customer_id)
        return original_run(customer_id, *args, **kwargs)

    workflow.execute = counted_execute
    workflow.run = counted_run

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()
        planner = None

        def run(self, query, session_id=None, user_id=None, request_id=None):
            task = workflow.plan_query(query)
            result = workflow.execute(
                task.input,
                AgentContext(
                    request_id=request_id,
                    session_id=session_id,
                    user_id=user_id,
                ),
            )
            return AgentResponse(
                success=True,
                output=(
                    f"{result.subject.customer_id} has a deterministic "
                    f"{result.risk_assessment.upper()} risk assessment."
                ),
                trace=[
                    Observation(
                        success=True,
                        output=result,
                        metadata={"capability": "workflow"},
                    )
                ],
                metadata={"request_id": request_id},
            )

    monkeypatch.setattr(api_main, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={
            "query": "What's C1001's risk?",
            "session_id": "targeted-risk-assessment",
            "user_id": "investigator",
        },
    )

    body = response.json()
    assert response.status_code == 200
    assert body["success"] is True
    assert body["metadata"]["intent"] == "risk_assessment"
    assert body["investigation"] is None
    assert body["output"] == (
        "C1001 has a deterministic MEDIUM risk assessment."
    )
    assert execute_calls == ["risk_assessment"]
    assert run_calls == []


@pytest.mark.parametrize(
    ("query", "expected_intent", "expected_workflow_executions"),
    [
        ("What fraud policy applies to C1001?", "policy_query", 0),
        (
            "Is C1001's shared device suspicious under our guidelines?",
            "combined_investigation_policy",
            1,
        ),
        ("Why is C1001 high risk?", "risk_explanation", 1),
    ],
)
def test_policy_and_risk_explanation_requests_use_agent_synthesis(
    monkeypatch, query, expected_intent, expected_workflow_executions
):
    from core.contracts.execution import AgentContext

    workflow = _make_actual_multi_entity_workflow()
    agent_calls = []
    workflow_execute_calls = []
    original_execute = workflow.execute

    def counted_execute(workflow_input, context):
        workflow_execute_calls.append(workflow_input.get("query_kind"))
        return original_execute(workflow_input, context)

    workflow.execute = counted_execute

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()

        def run(self, query, session_id=None, user_id=None, request_id=None):
            agent_calls.append((query, session_id, user_id, request_id))
            planned = workflow.plan_query(query)
            tasks = (
                planned.tasks
                if hasattr(planned, "tasks")
                else [planned]
                if planned is not None
                else []
            )
            observations = []
            for task in tasks:
                if task.metadata.get("capability") == "workflow":
                    output = workflow.execute(
                        task.input,
                        AgentContext(
                            request_id=request_id,
                            session_id=session_id,
                            user_id=user_id,
                        ),
                    )
                    observations.append(
                        Observation(
                            success=True,
                            output=output,
                            metadata={"capability": "workflow"},
                        )
                    )
                elif task.metadata.get("capability") == "retrieval":
                    observations.append(
                        Observation(
                            success=True,
                            output={
                                "context_found": True,
                                "results": [
                                    {
                                        "source": "shared_device_guidelines.md",
                                        "document_name": "shared_device_guidelines",
                                        "document": "A shared device is an investigative lead.",
                                        "score": 0.9,
                                        "chunk_index": 0,
                                    }
                                ],
                            },
                            metadata={"capability": "retrieval"},
                        )
                    )
            return AgentResponse(
                success=True,
                output="Grounded response",
                trace=observations,
                metadata={"request_id": request_id},
            )

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={
            "query": query,
            "session_id": f"synthesis-{expected_intent}",
            "user_id": "investigator",
        },
    )

    body = response.json()
    assert body["success"] is True
    assert body["output"] == "Grounded response"
    assert body["metadata"]["intent"] == expected_intent
    assert len(agent_calls) == 1
    assert len(workflow_execute_calls) == expected_workflow_executions


def test_mixed_single_customer_request_preserves_investigation_and_marks_request_partial(
    monkeypatch,
):
    workflow = _make_actual_multi_entity_workflow()
    run_calls = []
    original_run = workflow.run

    def counted_run(customer_id, *args, **kwargs):
        run_calls.append(customer_id)
        return original_run(customer_id, *args, **kwargs)

    workflow.run = counted_run

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()
        planner = None

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    client = TestClient(app)
    baseline = client.post(
        "/api/v1/fraud/investigate",
        json={
            "query": "Investigate C1001",
            "session_id": "mixed-single-baseline",
            "user_id": "investigator",
        },
    ).json()
    mixed_response = client.post(
        "/api/v1/fraud/investigate",
        json={
            "query": "Investigate C1001 and T1001",
            "session_id": "mixed-single",
            "user_id": "investigator",
        },
    )

    assert mixed_response.status_code == 200
    body = mixed_response.json()
    investigation = body["investigation"]
    assert body["success"] is False
    assert body["metadata"]["status"] == "complete"
    assert body["metadata"]["investigation_status"] == "complete"
    assert body["metadata"]["request_status"] == "partial"
    assert body["metadata"]["unsupported_identifiers"] == ["T1001"]
    assert "T1001" in body["error"]
    assert "C####" in body["error"]
    assert investigation["summary"]["customer_id"] == "C1001"
    assert investigation["summary"]["status"] == "complete"
    assert investigation["summary"]["risk_assessment"] == (
        baseline["investigation"]["summary"]["risk_assessment"]
    )
    assert investigation["summary"]["findings"] == baseline["investigation"]["summary"]["findings"]
    assert investigation["sqlite"] == baseline["investigation"]["sqlite"]
    assert run_calls == ["C1001", "C1001"]
    outcome = investigation["activity"][-1]
    assert outcome["event_type"] == "request_completed"
    assert outcome["status"] == "partial"
    assert body["trace"][-1]["request_id"] == body["request_id"]


def test_invalid_explicit_customer_id_does_not_discard_query_customer_or_unsupported_ids(
    monkeypatch,
):
    workflow = _make_actual_multi_entity_workflow()
    run_calls = []
    original_run = workflow.run

    def counted_run(customer_id, *args, **kwargs):
        run_calls.append(customer_id)
        return original_run(customer_id, *args, **kwargs)

    workflow.run = counted_run

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()
        planner = None

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={
            "query": "Investigate C1001 and T1001",
            "customer_id": "A100",
            "session_id": "invalid-explicit-customer",
            "user_id": "investigator",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is False
    assert body["metadata"]["request_status"] == "partial"
    assert body["metadata"]["unsupported_identifiers"] == ["A100", "T1001"]
    assert body["investigation"]["summary"]["customer_id"] == "C1001"
    assert body["investigation"]["summary"]["status"] == "complete"
    assert all(identifier in body["error"] for identifier in ("A100", "T1001"))
    assert run_calls == ["C1001"]


def test_actual_workflow_keeps_graph_failure_partial_in_multi_entity_api(monkeypatch):
    workflow = _make_actual_multi_entity_workflow(fail_graph_customer="C1002")
    run_calls = []
    original_run = workflow.run

    def counted_run(customer_id, *args, **kwargs):
        run_calls.append(customer_id)
        return original_run(customer_id, *args, **kwargs)

    workflow.run = counted_run

    class Registry:
        def get(self, name):
            assert name == "fraud_investigation"
            return workflow

    class RealAgent:
        workflow_registry = Registry()
        planner = None

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate C1001 and C1002", "session_id": "actual-partial", "user_id": "investigator"},
    )

    body = response.json()
    aggregate = body["aggregate_investigation"]
    partial = next(item for item in aggregate["entity_results"] if item["summary"]["customer_id"] == "C1002")
    assert body["success"] is False
    assert aggregate["outcome"] == "partial"
    assert body.get("failure") is None
    assert partial["summary"]["status"] == "partial"
    assert partial["summary"]["risk_assessment"] is None
    assert partial["deterministic_assessment"] is False
    assert partial["summary"]["evidence_availability"]["sqlite"] == "available"
    assert partial["summary"]["evidence_availability"]["neo4j"]["fraud_graph"] == "unavailable"
    assert run_calls == ["C1001", "C1002"]


def test_api_rejects_non_customer_identifier_instead_of_investigating_it(monkeypatch):
    class RealAgent:
        workflow_registry = object()

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: RealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate account A100", "session_id": "unsupported-id", "user_id": "investigator"},
    )

    body = response.json()
    assert body["success"] is False
    assert body["metadata"]["failure_category"] == "unsupported_identifier"
    assert body["metadata"]["unsupported_identifiers"] == ["A100"]
    assert "C####" in body["error"]


def test_rag_api_transparency_copies_actual_retrieval_fields():
    import numpy as np

    from api.main import _retrieve_rag_references
    from rag.retriever import Retriever
    from rag.vectorstore import VectorStore

    class Embedder:
        def encode(self, _query):
            return np.array([1.0, 0.0], dtype=np.float32)

    store = VectorStore(2)
    store.add(
        np.array([[1.0, 0.0]], dtype=np.float32),
        [{
            "content": "The original policy chunk excerpt.",
            "source": "policies/fraud.md",
            "document_name": "fraud",
            "document_title": "Fraud Policy",
            "title": "Alert handling",
            "chunk_index": 3,
        }],
    )
    retriever = Retriever(store, Embedder())

    class SourceRegistry:
        def get(self, name):
            assert name == "rag"
            return retriever

    class Planner:
        knowledge_source_registry = SourceRegistry()

    class RealAgent:
        planner = Planner()

    references, status = _retrieve_rag_references(RealAgent(), "Explain policy")

    assert status["status"] == "retrieved"
    assert status["returned_count"] == 1
    assert references == [{
        "source": "policies/fraud.md",
        "document_name": "fraud",
        "section_title": "Alert handling",
        "chunk_index": 3,
        "score": 1.0,
        "excerpt": "The original policy chunk excerpt.",
    }]


def test_rag_api_distinguishes_empty_results_from_retrieval_errors():
    from api.main import _retrieve_rag_references

    class Empty:
        last_retrieval_diagnostics = {"candidate_count": 1, "filtered_count": 1}

        def retrieve(self, _query, k):
            assert k == 3
            return []

    class Failed:
        def retrieve(self, _query, k):
            raise RuntimeError("private source path should not be exposed")

    class Registry:
        source = Empty()

        def get(self, _name):
            return self.source

    class Planner:
        knowledge_source_registry = Registry()

    class RealAgent:
        planner = Planner()

    empty_agent = RealAgent()
    empty_references, empty_status = _retrieve_rag_references(empty_agent, "Explain policy")
    assert empty_references == []
    assert empty_status["status"] == "no_results"
    assert empty_status["filtered_count"] == 1

    empty_agent.planner.knowledge_source_registry.source = Failed()
    failed_references, failed_status = _retrieve_rag_references(empty_agent, "Explain policy")
    assert failed_references == []
    assert failed_status["status"] == "error"
    assert failed_status["error"] == "RuntimeError"


def test_fraud_investigation_endpoint_reports_partial_graph_evidence(monkeypatch):
    class StubWorkflow:
        def execute(self, workflow_input, context):
            from apps.fraud.domain import Customer, InvestigationResult

            return InvestigationResult(
                subject=Customer("C1001", "Alice Smith"),
                findings=["Required Neo4j evidence is unavailable."],
                risk_assessment=None,
                status="partial",
                evidence_availability={
                    "sqlite": "available",
                    "neo4j": {
                        "customer_graph": "available",
                        "fraud_graph": "unavailable",
                    },
                },
                unavailable_resources=["fraud_graph"],
                resources_consulted=["customer_graph", "business_db"],
            )

    class StubRegistry:
        def get(self, name):
            assert name == "fraud_investigation"
            return StubWorkflow()

    class StubRealAgent:
        workflow_registry = StubRegistry()

    import api.main as main_module

    monkeypatch.setattr(main_module, "get_real_agent", lambda: StubRealAgent())
    try:
        response = TestClient(app).post(
            "/api/v1/fraud/investigate",
            json={
                "query": "Investigate C1001",
                "session_id": "session-fraud-partial",
                "user_id": "investigator",
            },
        )
        body = response.json()

        assert response.status_code == 200
        assert body["success"] is False
        assert body["investigation"]["summary"]["status"] == "partial"
        assert body["investigation"]["summary"]["risk_assessment"] is None
        assert body["investigation"]["deterministic_assessment"] is False
        assert body["investigation"]["narrative"]["deterministic_assessment"] is False
        outcome = body["investigation"]["activity"][-1]
        assert outcome["event_type"] == "request_completed"
        assert outcome["status"] == "partial"
        assert "fraud_graph evidence is unavailable" in " ".join(
            body["investigation"]["narrative"]["limitations"]
        )
        assert body["investigation"]["summary"]["evidence_availability"]["sqlite"] == "available"
        assert body["investigation"]["summary"]["evidence_availability"]["neo4j"]["fraud_graph"] == "unavailable"
        assert "fraud_graph" in body["error"]
        assert "No final risk classification" in body["error"]
    finally:
        app.dependency_overrides.clear()


def test_get_real_agent_calls_real_composition(monkeypatch):
    import api.main as main_module

    sentinel = object()
    main_module.get_real_agent.cache_clear()
    monkeypatch.setattr(main_module, "create_real_agent", lambda: sentinel)
    try:
        assert main_module.get_real_agent() is sentinel
    finally:
        main_module.get_real_agent.cache_clear()


def test_fraud_payload_adds_sqlite_evidence_and_keeps_mysql_compatibility():
    from apps.fraud.domain import Customer, InvestigationResult
    import api.main as main_module

    result = InvestigationResult(Customer("C1001", "Alice Smith"), risk_assessment="high")
    payload = main_module._build_investigation_payload(result, "request-1")

    assert payload["sqlite"] == {
        "transactions": [],
        "fraud_alerts": [],
        "investigation_records": [],
    }
    assert payload["mysql"] == payload["sqlite"]


def test_fraud_payload_preserves_customer_and_merchant_names_with_existing_contract():
    import json

    from apps.fraud.domain import Customer, InvestigationResult
    from core.contracts.evidence import Evidence, EvidenceSet
    import api.main as main_module

    transaction = {
        "transaction_id": "T11001",
        "account_id": "A1001",
        "customer_id": "C1001",
        "merchant_id": "M7001",
        "merchant_name": "Northwind Electronics",
        "customer_name": "Alice Smith",
        "amount": 1299.99,
        "currency": "GBP",
        "occurred_at": "2025-01-10T10:32:00+00:00",
        "status": "approved",
    }
    evidence = EvidenceSet(items=[
        Evidence(
            "business_db",
            json.dumps({"results": [transaction]}),
            "structured_data",
            {"step_id": "transactions"},
        )
    ])
    result = InvestigationResult(
        Customer("C1001", "Alice Smith", "high"),
        risk_assessment="high",
        supporting_evidence=evidence,
    )

    payload = main_module._build_investigation_payload(result, "request-names")

    assert payload["summary"]["customer_id"] == "C1001"
    assert payload["summary"]["customer_name"] == "Alice Smith"
    assert payload["summary"]["risk_assessment"] == "high"
    assert payload["sqlite"]["transactions"] == [transaction]
    assert payload["mysql"] == payload["sqlite"]
    assert payload["request_id"] == "request-names"
    assert payload["deterministic_assessment"] is True


def test_investigation_payload_exposes_only_recorded_sanitized_activity_fields():
    from apps.fraud.domain import Customer, InvestigationResult
    import api.main as main_module

    result = InvestigationResult(Customer("C1001"), risk_assessment="low")
    payload = main_module._build_investigation_payload(
        result,
        "request-activity",
        trace=[
            {
                "event_type": "step_execution",
                "request_id": "request-activity",
                "timestamp": "2026-01-01T00:00:00Z",
                "status": "completed",
                "task_id": "transactions",
                "resource_name": "business_db",
                "duration_ms": 12.5,
                "metadata": {"password": "[REDACTED]", "raw_content": "must not be copied"},
            },
            {
                "event_type": "request_completed",
                "request_id": "another-request",
                "status": "failed",
            },
            {"request_id": "request-activity", "metadata": {"event_type": "fabricated"}},
        ],
    )

    assert payload["activity"] == [{
        "event_type": "step_execution",
        "stage": "Step execution",
        "timestamp": "2026-01-01T00:00:00Z",
        "status": "completed",
        "task_id": "transactions",
        "resource_name": "business_db",
        "duration_ms": 12.5,
    }]
    assert "raw_content" not in str(payload["activity"])


@pytest.mark.parametrize("outcome", ["completed", "partial", "failed"])
def test_investigation_activity_preserves_request_outcome_status(outcome):
    import api.main as main_module

    activity = main_module._investigation_activity(
        [{
            "event_type": "request_completed",
            "request_id": "request-outcome",
            "status": outcome,
            "timestamp": "2026-11-30T00:00:00Z",
            "metadata": {"secret": "must not be exposed"},
        }],
        "request-outcome",
    )

    assert activity == [{
        "event_type": "request_completed",
        "stage": "Request outcome",
        "timestamp": "2026-11-30T00:00:00Z",
        "status": outcome,
    }]


def test_failed_investigation_response_contains_correlated_final_outcome(monkeypatch):
    import api.main as main_module

    def fail_composition():
        raise RuntimeError("internal setup details")

    monkeypatch.setattr(main_module, "get_real_agent", fail_composition)
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate C1001", "session_id": "session-failed"},
    )

    body = response.json()
    final_event = body["trace"][-1]
    assert response.status_code == 200
    assert final_event["event_type"] == "request_completed"
    assert final_event["request_id"] == body["request_id"]
    assert final_event["status"] == "failed"
    assert "internal setup details" not in str(body["trace"])


def test_missing_customer_id_is_rejected_for_investigation(monkeypatch):
    class StubRealAgent:
        workflow_registry = object()

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: StubRealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate this account for suspicious activity", "session_id": "missing-customer", "user_id": "investigator"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is False
    assert "customer ID is required" in body["error"]
    assert body["failure"]["category"] == "missing_customer"
    assert body["failure"]["request_id"] == body["request_id"]
    assert body["failure"]["retryable"] is True


def test_unknown_customer_is_returned_as_authoritative_not_found(monkeypatch):
    from core.contracts.workflow import WorkflowExecutionError

    class StubWorkflow:
        def execute(self, workflow_input, context):
            raise WorkflowExecutionError(
                "The requested customer was not found in the authoritative customer graph.",
                terminal=True,
                retryable=False,
                authoritative=True,
                failure_category="not_found",
            )

    class StubRegistry:
        def get(self, name):
            return StubWorkflow()

    class StubRealAgent:
        workflow_registry = StubRegistry()

    import api.main as main_module
    monkeypatch.setattr(main_module, "get_real_agent", lambda: StubRealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate C9999", "session_id": "unknown-customer", "user_id": "investigator"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is False
    assert "not found" in body["error"]
    assert body["metadata"]["failure_category"] == "not_found"
    assert body["failure"]["category"] == "not_found"
    assert body["failure"]["retryable"] is False


def test_infrastructure_failure_uses_safe_structured_error_without_losing_retryability(
    monkeypatch,
):
    from core.contracts.workflow import WorkflowExecutionError

    class StubWorkflow:
        def execute(self, workflow_input, context):
            raise WorkflowExecutionError(
                "private database path and connection details",
                terminal=True,
                retryable=True,
                authoritative=True,
                failure_category="infrastructure",
            )

    class StubRegistry:
        def get(self, name):
            return StubWorkflow()

    class StubRealAgent:
        workflow_registry = StubRegistry()

    monkeypatch.setattr(api_main, "get_real_agent", lambda: StubRealAgent())
    response = TestClient(app).post(
        "/api/v1/fraud/investigate",
        json={"query": "Investigate C1001", "session_id": "infra-failure"},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["success"] is False
    assert body["failure"] == {
        "category": "infrastructure",
        "request_id": body["request_id"],
        "message": (
            "The investigation could not be completed because a required data "
            "source is unavailable."
        ),
        "retryable": True,
    }
    assert "private database path" not in response.text
