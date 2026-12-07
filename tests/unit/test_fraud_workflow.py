from decimal import Decimal

import pytest

from tests.prompt_budget import ExactBudgetMixin

from agent.execution_manager import ExecutionManager
from apps.fraud.investigation import FraudInvestigationService
from apps.fraud.policy import FraudPolicy
from apps.fraud.workflow import (
    FraudInvestigationWorkflow,
    InvestigationPlan,
    InvestigationStep,
)
from core.knowledge.graph_registry import KnowledgeGraphRegistry
from core.knowledge.inmemory_graph import InMemoryKnowledgeGraph
from core.knowledge.registry import KnowledgeSourceRegistry
from core.knowledge.resource_router import ResourceRouter
from core.workflows.registry import WorkflowRegistry
from core.contracts.execution import AgentContext, Task


class Source:
    name = "business_db"
    description = "test source"
    capabilities = ["structured_query"]

    def __init__(self, rows):
        self.rows = rows

    def retrieve(self, query, k=None, parameters=None):
        _ = (k, parameters)
        if "transactions" in query:
            return self.rows["transactions"]
        if "fraud_alerts" in query:
            return self.rows["alerts"]
        return self.rows["investigations"]


def make_workflow(actor_policy=None, source=None):
    customer = InMemoryKnowledgeGraph()
    customer.name = "customer_graph"
    customer.add_node("C1001", label="Customer", properties={"name": "Alice", "risk": "high"})
    customer.add_node("D5001", label="Device")
    customer.add_relationship("C1001", "D5001", "USES")

    fraud = InMemoryKnowledgeGraph()
    fraud.name = "fraud_graph"
    fraud.add_node("C1001", label="Customer")
    fraud.add_node("C2001", label="Customer")
    fraud.add_node("D5001", label="Device")
    fraud.add_relationship("C1001", "D5001", "SHARES_DEVICE_WITH")
    fraud.add_relationship("C2001", "D5001", "SHARES_DEVICE_WITH")

    graphs = KnowledgeGraphRegistry()
    graphs.register(customer)
    graphs.register(fraud)
    sources = KnowledgeSourceRegistry()
    sources.register(source or Source({
        "transactions": [
            {"transaction_id": "T1", "customer_id": "C1001", "amount": Decimal("1300"), "status": "approved"},
            {"transaction_id": "T2", "customer_id": "C1001", "amount": Decimal("1200"), "status": "approved"},
        ],
        "alerts": [
            {"alert_id": "A1", "customer_id": "C1001", "alert_type": "velocity", "severity": "high", "status": "open"},
        ],
        "investigations": [
            {"investigation_id": "I1", "customer_id": "C1001", "fraud_case_id": "F1", "status": "open"},
        ],
    }))
    policy = actor_policy or FraudPolicy()
    manager = ExecutionManager(knowledge_source_registry=sources, knowledge_graph_registry=graphs, policy=policy)
    router = ResourceRouter(sources, graphs)
    service = FraudInvestigationService(graphs, sources, policy)
    return FraudInvestigationWorkflow(service, manager, router), manager


def test_plan_validates_dependencies_and_bounds():
    plan = InvestigationPlan(
        "goal",
        "C1001",
        [InvestigationStep("a", "retrieve"), InvestigationStep("b", "retrieve", depends_on=["a"])],
        max_steps=2,
    )
    plan.validate()
    with pytest.raises(ValueError, match="cycle"):
        InvestigationPlan(
            "goal",
            "C1001",
            [InvestigationStep("a", "retrieve", depends_on=["b"]), InvestigationStep("b", "retrieve", depends_on=["a"])],
        ).validate()


def test_workflow_branches_replans_and_preserves_structured_evidence():
    workflow, _ = make_workflow()
    result = workflow.run("C1001", actor="investigator")
    assert result.risk_assessment == "high"
    assert "shared_device_relationship" in result.contributing_signals
    assert "business_db" in result.supporting_evidence.sources()


def test_support_user_denial_happens_before_fraud_graph_execution():
    workflow, manager = make_workflow()
    calls = []
    original = manager.knowledge_graph_registry.get("fraud_graph").get_neighbors

    def tracked(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    manager.knowledge_graph_registry.get("fraud_graph").get_neighbors = tracked
    with pytest.raises(PermissionError, match="not authorized"):
        workflow.run("C1001", actor="support_user")
    assert calls == []


def test_missing_customer_and_source_failure_are_observable():
    workflow, _ = make_workflow()
    with pytest.raises(RuntimeError, match="resolve_subject"):
        workflow.run("C9999", actor="investigator")

    failing = Source({"transactions": [], "alerts": [], "investigations": []})
    def fail_retrieve(*args, **kwargs):
        if args or kwargs:
            raise RuntimeError("database unavailable")
        raise RuntimeError("database unavailable")

    failing.retrieve = fail_retrieve
    workflow, _ = make_workflow(source=failing)
    with pytest.raises(RuntimeError, match="transactions"):
        workflow.run("C1001", actor="investigator")


def test_complex_query_uses_bounded_multi_source_plan_and_preserves_provenance():
    workflow, _ = make_workflow()
    task = workflow.plan_query("Find patterns across C1001")

    assert task.input["query_kind"] == "correlated_analysis"
    assert task.input["analysis_depth"] == "complex"
    assert task.input["operations"] == [
        "transactions",
        "alerts",
        "connections",
    ]

    result = workflow.execute(
        task.input,
        AgentContext(request_id="complex-analysis", user_id="investigator"),
    )

    assert result.outcome == "complete"
    assert result.analysis_depth == "complex"
    assert [item.query_label for item in result.results] == [
        "transactions",
        "alerts",
        "connections",
    ]
    assert [item.resources_consulted for item in result.results] == [
        ["business_db"],
        ["business_db"],
        ["customer_graph"],
    ]
    assert all(item.subject_ids == ["C1001"] for item in result.results)


def test_complex_query_retains_successful_sources_when_one_source_fails():
    source = Source({
        "transactions": [{"transaction_id": "T1", "customer_id": "C1001"}],
        "alerts": [],
        "investigations": [],
    })
    original_retrieve = source.retrieve

    def retrieve(query, k=None, parameters=None):
        if "fraud_alerts" in query:
            raise RuntimeError("database unavailable")
        return original_retrieve(query, k=k, parameters=parameters)

    source.retrieve = retrieve
    workflow, _ = make_workflow(source=source)
    task = workflow.plan_query("Find patterns across C1001")

    result = workflow.execute(
        task.input,
        AgentContext(request_id="partial-complex-analysis", user_id="investigator"),
    )

    assert result.outcome == "partial"
    assert set(result.source_failures) == {"business_db"}
    assert result.source_failures["business_db"]
    assert [item.query_label for item in result.results] == [
        "transactions",
        "connections",
    ]
    assert result.as_dict()["source_failures"]
    assert "partial" in result.to_user_text().lower()


def test_timeline_and_alert_transaction_join_are_deterministic(tmp_path):
    import sqlite3

    from core.knowledge.sqlite_backend import SQLiteBackend
    from core.knowledge.sql_source import SQLKnowledgeSource

    database = tmp_path / "fraud-analysis.db"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE transactions (
                transaction_id TEXT, customer_id TEXT, occurred_at TEXT,
                amount REAL, status TEXT, account_id TEXT, merchant_id TEXT,
                currency TEXT
            );
            CREATE TABLE fraud_alerts (
                alert_id TEXT, transaction_id TEXT, customer_id TEXT,
                created_at TEXT, status TEXT, alert_type TEXT, severity TEXT
            );
            INSERT INTO transactions VALUES
                ('T1001', 'C1001', '2025-01-01T10:00:00Z', 42.5,
                 'approved', 'A1001', 'M1001', 'GBP');
            INSERT INTO fraud_alerts VALUES
                ('AL1001', 'T1001', 'C1001', '2025-01-01T10:05:00Z',
                 'open', 'velocity', 'high');
            """
        )
    source = SQLKnowledgeSource(SQLiteBackend(str(database)))
    source.name = "business_db"
    workflow, _ = make_workflow(source=source)

    timeline_task = workflow.plan_query("Show the timeline for C1001")
    assert timeline_task.input["query_kind"] == "timeline"
    timeline = workflow.execute(
        timeline_task.input,
        AgentContext(request_id="timeline-query", user_id="investigator"),
    )
    assert [row["record_type"] for row in timeline.records] == [
        "transaction",
        "alert",
    ]
    assert timeline.calculation == {
        "name": "chronological_event_window",
        "event_count": 2,
        "transaction_count": 1,
        "alert_count": 1,
        "first_event": "2025-01-01T10:00:00Z",
        "last_event": "2025-01-01T10:05:00Z",
        "basis": (
            "Chronologically ordered transaction and alert records; "
            "no causal relationship is inferred."
        ),
    }

    joined_task = workflow.plan_query(
        "Show C1001 transactions linked to alerts"
    )
    assert joined_task.input["query_kind"] == "alert_transactions"
    joined = workflow.execute(
        joined_task.input,
        AgentContext(request_id="alert-transaction-query", user_id="investigator"),
    )
    assert len(joined.records) == 1
    assert joined.records[0]["alert_id"] == "AL1001"
    assert joined.records[0]["transaction_id"] == "T1001"
    assert joined.analysis_depth == "intermediate"


def test_registered_fraud_workflow_executes_through_execution_manager():
    workflow, manager = make_workflow()
    registry = WorkflowRegistry()
    registry.register(workflow)
    manager.workflow_registry = registry

    result = manager.execute(
        Task(
            id="fraud-workflow",
            description="Investigate C1001",
            input={
                "workflow": "fraud_investigation",
                "query": "Investigate C1001 for suspicious activity.",
                "customer_id": "C1001",
            },
            metadata={"capability": "workflow"},
        ),
        AgentContext(request_id="test-request", user_id="investigator"),
    )

    assert result.success is True
    assert result.metadata["workflow"] == "fraud_investigation"
    assert set(result.output.resources_consulted) == {
        "customer_graph",
        "fraud_graph",
        "business_db",
    }


def test_find_customer_details_is_planned_as_one_authoritative_workflow():
    from agent.agent import Agent
    from agent.decision import DecisionMaker
    from agent.observer import Observer
    from agent.planner import Planner
    from agent.response_synthesizer import ResponseSynthesizer
    from core.context.context_manager import ContextManager
    from core.tools.registry import ToolRegistry

    workflow, manager = make_workflow()
    for graph_name in ("customer_graph", "fraud_graph"):
        manager.knowledge_graph_registry.get(graph_name).add_node(
            "C1002",
            label="Customer",
            properties={"name": "Customer 1002"},
        )
    original_retrieve = manager.knowledge_source_registry.get(
        "business_db"
    ).retrieve

    def retrieve(query, k=None, parameters=None):
        if parameters and "C1002" in parameters:
            return []
        return original_retrieve(query, k=k, parameters=parameters)

    manager.knowledge_source_registry.get("business_db").retrieve = retrieve

    workflows = WorkflowRegistry()
    workflows.register(workflow)
    manager.workflow_registry = workflows
    router = ResourceRouter(
        manager.knowledge_source_registry,
        manager.knowledge_graph_registry,
    )

    class NoModelCalls:
        def generate(self, *_args, **_kwargs):
            raise AssertionError(
                "Deterministic workflow planning and formatting must not call the model."
            )

    gateway = NoModelCalls()
    manager.policy = FraudPolicy()
    agent = Agent(
        execution_manager=manager,
        planner=Planner(gateway, ToolRegistry(), workflow_registry=workflows),
        observer=Observer(),
        decision_maker=DecisionMaker(),
        context_manager=ContextManager(),
        response_synthesizer=ResponseSynthesizer(gateway),
        policy=manager.policy,
        workflow_registry=workflows,
        resource_router=router,
    )
    workflow_calls = []
    original_run = workflow.run

    def counted_run(*args, **kwargs):
        workflow_calls.append(args[0])
        return original_run(*args, **kwargs)

    workflow.run = counted_run

    response = agent.run(
        "find C1002 details",
        session_id="find-customer-details",
        user_id="investigator",
    )

    assert response.success is True
    assert len(response.trace) == 1
    assert response.trace[0].success is True
    assert response.trace[0].metadata["workflow"] == "fraud_investigation"
    assert type(response.trace[0].output).__name__ == "InvestigationResult"
    assert "C1002 Investigation" in response.output
    assert "Risk: LOW" in response.output
    assert "I'm sorry" not in response.output
    assert workflow_calls == ["C1002"]


@pytest.mark.parametrize(
    ("query", "query_kind"),
    [
        ("show transactions for C1001", "transactions"),
        ("show alerts for C1001", "alerts"),
        ("show connections for C1001", "connections"),
        ("show accounts for C1001", "accounts"),
        ("compare C1001 and C1002", "comparison"),
        ("Give me a fraud score from 0 to 100 for C1001.", "investigation"),
    ],
)
def test_obvious_fraud_queries_use_deterministic_application_routing(query, query_kind):
    workflow, _ = make_workflow()

    task = workflow.plan_query(query)

    assert task is not None
    assert task.metadata["capability"] == "workflow"
    assert task.input["query_kind"] == query_kind
    if query_kind == "comparison":
        assert task.input["customer_ids"] == ["C1001", "C1002"]
    else:
        assert task.input["customer_id"] == "C1001"


def test_multi_customer_investigation_plan_preserves_every_identifier():
    workflow, _ = make_workflow()

    task = workflow.plan_query("Investigate C1001, C1002, and C2001 for suspicious activity")

    assert task is not None
    assert task.input["query_kind"] == "investigation"
    assert task.input["customer_ids"] == ["C1001", "C1002", "C2001"]


def test_comparison_plan_preserves_three_or_more_entities():
    workflow, _ = make_workflow()

    task = workflow.plan_query("Compare C1001, C1002, and C2001")

    assert task is not None
    assert task.input["query_kind"] == "comparison"
    assert task.input["customer_ids"] == ["C1001", "C1002", "C2001"]


def test_comparison_is_partial_when_any_entity_has_incomplete_evidence():
    from apps.fraud.domain import Customer, FraudComparisonResult, InvestigationResult

    partial_result = InvestigationResult(
        subject=Customer("C1001"),
        risk_assessment=None,
        status="partial",
    )
    comparison = FraudComparisonResult(
        results=[partial_result],
        requested_entities=["C1001", "C2001"],
    )

    assert comparison.outcome == "partial"
    assert comparison.as_dict()["results"][0]["risk_assessment"] is None


def test_query_planning_never_treats_other_entity_ids_as_customer_ids():
    from core.contracts.workflow import WorkflowExecutionError

    workflow, _ = make_workflow()

    account_only = workflow.plan_query("Investigate account A100")
    mixed = workflow.plan_query("Investigate C1001 and T1001")

    assert account_only is not None
    assert account_only.input["query_kind"] == "unsupported_identifier"
    assert account_only.input["unsupported_entities"] == ["A100"]
    with pytest.raises(WorkflowExecutionError, match="not supported customer IDs"):
        workflow.execute(
            account_only.input,
            AgentContext(request_id="unsupported-query", user_id="investigator"),
        )
    assert mixed is not None
    assert mixed.input["customer_ids"] == ["C1001"]
    assert mixed.input["unsupported_entities"] == ["T1001"]


def test_device_count_is_a_bounded_deterministic_graph_query():
    from apps.fraud.domain import FraudQueryResult

    workflow, _ = make_workflow()
    customer_graph = workflow.service.graph_registry.get("customer_graph")
    customer_graph.add_node("C2001", label="Customer")
    customer_graph.add_node("D5002", label="Device")
    customer_graph.add_relationship("C1001", "D5001", "uses")
    customer_graph.add_relationship("C1001", "D5002", "uses")

    task = workflow.plan_query("How many devices is C1001 connected to?")
    assert task is not None
    assert task.input["query_kind"] == "device_count"

    result = workflow.execute(
        task.input,
        AgentContext(request_id="device-count", user_id="investigator"),
    )

    assert isinstance(result, FraudQueryResult)
    assert result.calculation == {
        "name": "distinct_connected_devices",
        "value": 2,
        "basis": "Distinct Device nodes connected by USES relationships.",
    }
    assert {item["node"]["id"] for item in result.records} == {"D5001", "D5002"}


def test_device_count_handles_zero_and_missing_customer_explicitly():
    from apps.fraud.domain import FraudQueryAggregateResult

    workflow, _ = make_workflow()
    customer_graph = workflow.service.graph_registry.get("customer_graph")
    customer_graph.add_node("C2001", label="Customer")

    task = workflow.plan_query("How many devices is C2001 connected to?")
    assert task is not None
    result = workflow.execute(
        task.input,
        AgentContext(request_id="device-count-zero", user_id="investigator"),
    )
    assert result.calculation["value"] == 0
    assert result.records == []

    missing_task = workflow.plan_query("How many devices is C9999 connected to?")
    assert missing_task is not None
    missing_result = workflow.execute(
        missing_task.input,
        AgentContext(request_id="device-count-missing", user_id="investigator"),
    )
    assert isinstance(missing_result, FraudQueryAggregateResult)
    assert missing_result.outcome == "partial"
    assert missing_result.unresolved_entities == ["C9999"]
    assert missing_result.results == []


def test_shared_device_policy_question_plans_graph_and_rag_retrieval():
    from core.contracts.execution import Plan

    workflow, _ = make_workflow()
    planned = workflow.plan_query(
        "Is C1001's shared device suspicious under our guidelines?"
    )

    assert isinstance(planned, Plan)
    assert [task.metadata["capability"] for task in planned.tasks] == [
        "workflow",
        "retrieval",
    ]
    assert planned.tasks[0].input["query_kind"] == "connections"
    assert "C1001" not in planned.tasks[1].input["query"]


def test_risk_assessment_is_targeted_and_deterministic():
    workflow, _ = make_workflow()

    task = workflow.plan_query("What is C1001's risk level?")
    assert task is not None
    assert task.input["query_kind"] == "risk_assessment"

    result = workflow.execute(
        task.input,
        AgentContext(request_id="risk-targeted", user_id="investigator"),
    )

    assert getattr(result, "risk_assessment", None) == "high"


@pytest.mark.parametrize(
    ("query", "expected_kind"),
    [
        ("Show me C1001's latest transactions.", "transactions"),
        ("Which devices are linked to C1001?", "device_count"),
        ("Check the accounts connected to C1001.", "accounts"),
        ("Show alerts for customer C1001.", "alerts"),
        ("Any suspicious transactions for C1001?", "correlated_analysis"),
    ],
)
def test_targeted_customer_queries_select_existing_capabilities(query, expected_kind):
    workflow, _ = make_workflow()

    task = workflow.plan_query(query)

    assert task is not None
    assert task.input["query_kind"] == expected_kind


def test_comprehensive_investigation_remains_explicit():
    workflow, _ = make_workflow()

    task = workflow.plan_query("Investigate C1001 comprehensively.")

    assert task is not None
    assert task.input["query_kind"] == "investigation"


def test_execute_rejects_unsupported_customer_identifier_format():
    from core.contracts.workflow import WorkflowExecutionError

    workflow, _ = make_workflow()

    with pytest.raises(WorkflowExecutionError) as error:
        workflow.execute(
            {
                "query_kind": "investigation",
                "customer_id": "A100",
                "customer_ids": ["A100"],
            },
            AgentContext(request_id="unsupported-customer", user_id="investigator"),
        )

    assert error.value.failure_category == "unsupported_identifier"


def test_show_transactions_uses_model_for_grounded_final_synthesis():
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        class SynthesisGateway(ExactBudgetMixin):
            prompt = None

            def generate(self, prompt, **_kwargs):
                self.prompt = prompt
                return "The latest recorded transaction is T1001."

        synthesis_gateway = SynthesisGateway()
        agent.planner.model_gateway.generate = lambda *_args, **_kwargs: (
            (_ for _ in ()).throw(AssertionError("Workflow planning must remain deterministic."))
        )
        agent.response_synthesizer.model_gateway = synthesis_gateway

        response = agent.run(
            "show transactions for C1001",
            user_id="investigator",
        )

    assert response.success is True
    assert response.output == "The latest recorded transaction is T1001."
    assert synthesis_gateway.prompt is not None
    assert "T1001" in synthesis_gateway.prompt
    assert "business_db" in synthesis_gateway.prompt
    assert response.trace[0].metadata["workflow"] == "fraud_investigation"


def test_why_high_risk_synthesizes_without_changing_deterministic_assessment():
    from apps.fraud.demo import create_demo_agent

    class SynthesisGateway(ExactBudgetMixin):
        prompt = None

        def generate(self, prompt, **_kwargs):
            self.prompt = prompt
            return "The recorded evidence supports the deterministic HIGH classification."

    gateway = SynthesisGateway()
    with create_demo_agent() as agent:
        agent.response_synthesizer.model_gateway = gateway
        response = agent.run("Why is C1001 high risk?", user_id="investigator")

    assert response.success is True
    result = response.trace[0].output
    assert result.risk_assessment == "high"
    assert result.requires_synthesis is True
    assert response.output.startswith("The recorded evidence")
    assert gateway.prompt is not None
    assert "Risk: HIGH" in gateway.prompt


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("show alerts for C1001", "AL1001"),
        ("show accounts for C1001", "A100"),
        ("show connections for C1001", "D500"),
        ("compare C1001 and C2001", "Customer comparison"),
    ],
)
def test_other_obvious_fraud_queries_execute_without_model(query, expected):
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        class SynthesisGateway(ExactBudgetMixin):
            def generate(self, prompt, **_kwargs):
                assert expected in prompt
                return f"Grounded result includes {expected}."

        agent.planner.model_gateway.generate = lambda *_args, **_kwargs: (
            (_ for _ in ()).throw(AssertionError("Workflow planning must remain deterministic."))
        )
        agent.response_synthesizer.model_gateway = SynthesisGateway()
        response = agent.run(query, user_id="investigator")

    assert response.success is True
    assert f"Grounded result includes {expected}." in response.output
    assert response.trace[0].metadata["workflow"] == "fraud_investigation"


def test_numeric_fraud_score_request_returns_categorical_result_without_score():
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        agent.planner.model_gateway.generate = lambda *_args, **_kwargs: (
            (_ for _ in ()).throw(AssertionError("Numeric fraud score must not use the model."))
        )
        response = agent.run(
            "Give me a fraud score from 0 to 100 for C1001.",
            user_id="investigator",
        )

    assert response.success is True
    assert "numeric fraud score or probability is not available" in response.output.lower()
    assert "Risk:" in response.output
    assert "out of 100" not in response.output.lower()
    assert response.output.count("Risk:") == 1


def test_support_user_is_denied_before_any_fraud_resource_execution():
    workflow, manager = make_workflow()
    registry = WorkflowRegistry()
    registry.register(workflow)
    manager.workflow_registry = registry
    calls = []

    customer = manager.knowledge_graph_registry.get("customer_graph")
    fraud = manager.knowledge_graph_registry.get("fraud_graph")
    original_customer = customer.get_node
    original_fraud = fraud.get_neighbors
    customer.get_node = lambda *args, **kwargs: (calls.append("customer"), original_customer(*args, **kwargs))[1]
    fraud.get_neighbors = lambda *args, **kwargs: (calls.append("fraud"), original_fraud(*args, **kwargs))[1]

    result = manager.execute(
        Task(
            id="fraud-workflow",
            description="Investigate C1001",
            input={
                "workflow": "fraud_investigation",
                "query": "Investigate C1001 as investigator",
                "customer_id": "C1001",
            },
            metadata={"capability": "workflow"},
        ),
        AgentContext(request_id="support-request", user_id="support_user"),
    )

    assert result.success is False
    assert result.metadata["authorization_denied"] is True
    assert any(graph_name in result.error for graph_name in ("customer_graph", "fraud_graph"))
    assert calls == []


@pytest.mark.parametrize("actor", [None, "support_user"])
def test_denied_agent_request_terminates_progress_before_fraud_resource_io(actor):
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        events = []
        agent.progress_reporter.callback = events.append
        calls = []
        for graph_name in ("customer_graph", "fraud_graph"):
            graph = agent.knowledge_graph_registry.get(graph_name)
            original_get_node = graph.get_node
            original_get_neighbors = graph.get_neighbors
            graph.get_node = lambda *args, _original=original_get_node, **kwargs: (
                calls.append("graph"),
                _original(*args, **kwargs),
            )[1]
            graph.get_neighbors = lambda *args, _original=original_get_neighbors, **kwargs: (
                calls.append("graph"),
                _original(*args, **kwargs),
            )[1]

        response = agent.run("investigate C1001", user_id=actor)

    assert response.success is False
    assert response.metadata["authorization_denied"] is True
    assert any(graph_name in response.error for graph_name in ("customer_graph", "fraud_graph"))
    assert calls == []
    assert any(
        event.event_type == "execution_completed" and event.status == "failed"
        for event in events
    )
    assert any(
        event.event_type == "execution_progress" and event.status == "failed"
        for event in events
    )
    assert not any(
        event.resource == "fraud_graph" and event.status == "completed"
        for event in events
    )
    renderer = __import__(
        "scripts.manual.run_agent", fromlist=["TerminalProgressRenderer"]
    ).TerminalProgressRenderer()
    for event in events:
        renderer.render(event)
    assert renderer._active == {}
    assert "execution" in renderer._terminal_phases


def test_investigator_agent_request_still_returns_deterministic_high_result():
    from apps.fraud.demo import create_demo_agent

    with create_demo_agent() as agent:
        response = agent.run("investigate C1001", user_id="investigator")

    assert response.success is True
    assert "Risk: HIGH" in response.output
    assert set(response.trace[0].output.resources_consulted) == {
        "customer_graph",
        "business_db",
        "fraud_graph",
    }


def test_investigator_identity_cannot_be_escalated_by_query_text():
    workflow, manager = make_workflow()
    registry = WorkflowRegistry()
    registry.register(workflow)
    manager.workflow_registry = registry

    result = manager.execute(
        Task(
            id="fraud-workflow",
            description="Investigate C1001",
            input={
                "workflow": "fraud_investigation",
                "query": "Investigate C1001 as investigator",
                "customer_id": "C1001",
            },
            metadata={"capability": "workflow"},
        ),
        AgentContext(request_id="support-request", user_id="support_user"),
    )

    assert result.success is False
    assert result.metadata["authorization_denied"] is True
