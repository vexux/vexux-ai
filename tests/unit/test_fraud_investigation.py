from decimal import Decimal

import pytest

from apps.fraud.domain import Customer, InvestigationResult, Transaction
from apps.fraud.investigation import FraudInvestigationService
from apps.fraud.workflow import FraudInvestigationPlanner
from apps.fraud.identity import DEFAULT_ACTOR
from apps.fraud.policy import FraudPolicy
from core.contracts.evidence import Evidence, EvidenceSet
from core.knowledge.graph_registry import KnowledgeGraphRegistry
from core.knowledge.inmemory_graph import InMemoryKnowledgeGraph
from core.knowledge.registry import KnowledgeSourceRegistry


class FakeSource:
    name = "business_db"
    description = "fake business source"
    capabilities = ["structured_query"]

    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def retrieve(self, query, k=None, parameters=None):
        self.queries.append((query, parameters))
        if "transactions" in query:
            return self.rows["transactions"]
        if "fraud_alerts" in query:
            return self.rows["alerts"]
        return self.rows["investigations"]


def make_service(source=None):
    customer_graph = InMemoryKnowledgeGraph()
    customer_graph.name = "customer_graph"
    customer_graph.add_node("C1001", label="Customer", properties={"name": "Alice", "risk": "high"})
    customer_graph.add_node("D5001", label="Device")
    customer_graph.add_relationship("C1001", "D5001", "USES")

    fraud_graph = InMemoryKnowledgeGraph()
    fraud_graph.name = "fraud_graph"
    fraud_graph.add_node("C1001", label="Customer")
    fraud_graph.add_node("C1002", label="Customer")
    fraud_graph.add_node("D5001", label="Device")
    fraud_graph.add_relationship("C1001", "D5001", "USES")
    fraud_graph.add_relationship("C1002", "D5001", "USES")
    fraud_graph.add_relationship("C1001", "C1002", "SHARES_DEVICE_WITH")

    graphs = KnowledgeGraphRegistry()
    graphs.register(customer_graph)
    graphs.register(fraud_graph)
    sources = KnowledgeSourceRegistry()
    sources.register(source or FakeSource({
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
    return FraudInvestigationService(graphs, sources, FraudPolicy()), fraud_graph


def test_domain_entity_validation_and_result_contract():
    with pytest.raises(ValueError):
        Customer("")
    with pytest.raises(ValueError):
        Transaction("T1", "C1001", -1, "approved")
    result = InvestigationResult(Customer("C1001"), risk_assessment="medium")
    assert result.as_dict()["subject"]["customer_id"] == "C1001"


def test_investigation_result_preserves_customer_name_from_neo4j_properties():
    service, _ = make_service()

    result = service.build_result(
        customer_node={
            "id": "C1001",
            "properties": {"full_name": "Alice Smith", "risk_level": "high"},
        },
        fraud_neighbors=[],
        transaction_rows=[],
        alert_rows=[],
        investigation_rows=[],
    )

    assert result.subject.name == "Alice Smith"
    assert result.subject.risk_level == "high"
    assert result.as_dict()["subject"] == {
        "customer_id": "C1001",
        "name": "Alice Smith",
        "risk_level": "high",
    }


def test_partial_result_uses_sqlite_customer_name_when_graph_name_is_missing():
    service, _ = make_service()

    result = service.build_partial_result(
        "C1001",
        graph_availability={"customer_graph": "available", "fraud_graph": "unavailable"},
        transaction_rows=[{"customer_name": "Alice Smith"}],
        alert_rows=[],
        investigation_rows=[],
        evidence=EvidenceSet(),
        resources_consulted=["business_db"],
        customer_node={"id": "C1001", "properties": {}},
    )

    assert result.status == "partial"
    assert result.subject.name == "Alice Smith"
    assert result.risk_assessment is None
    assert result.as_dict()["subject"]["name"] == "Alice Smith"


def test_fail_closed_partial_retrieval_projects_customer_and_merchant_names():
    source = FakeSource({
        "transactions": [
            {
                "transaction_id": "T1",
                "customer_id": "C1001",
                "merchant_id": "M7001",
                "merchant_name": "Northwind Electronics",
                "customer_name": "Alice Smith",
                "amount": Decimal("1300"),
                "currency": "GBP",
                "occurred_at": "2025-01-10T10:32:00+00:00",
                "status": "approved",
            },
        ],
        "alerts": [],
        "investigations": [],
    })
    service, _ = make_service(source)
    service.fail_closed_graph_evidence = True

    def unavailable_customer_node(_customer_id):
        raise RuntimeError("customer graph is unavailable")

    service.graph_registry.get("customer_graph").get_node = unavailable_customer_node
    result = service.investigate("C1001", actor="investigator")

    transaction_query = source.queries[0][0]
    assert "LEFT JOIN merchants AS m" in transaction_query
    assert "m.merchant_name AS merchant_name" in transaction_query
    assert "LEFT JOIN customers AS c" in transaction_query
    assert "c.full_name AS customer_name" in transaction_query
    assert result.status == "partial"
    assert result.subject.name == "Alice Smith"
    assert result.as_dict()["evidence"][0]["content"].find(
        "Northwind Electronics"
    ) >= 0


def test_transaction_projection_joins_merchant_and_customer_names():
    source = FakeSource({
        "transactions": [
            {
                "transaction_id": "T1",
                "customer_id": "C1001",
                "merchant_id": "M7001",
                "merchant_name": "Northwind Electronics",
                "customer_name": "Alice Smith",
                "amount": Decimal("1300"),
                "currency": "GBP",
                "occurred_at": "2025-01-10T10:32:00+00:00",
                "status": "approved",
            },
        ],
        "alerts": [],
        "investigations": [],
    })
    service, _ = make_service(source)
    result = service.investigate("C1001", actor="investigator")

    query = source.queries[0][0]
    assert "LEFT JOIN merchants AS m" in query
    assert "m.merchant_name AS merchant_name" in query
    assert "c.full_name AS customer_name" in query
    assert result.subject.name == "Alice"
    assert result.risk_assessment == "medium"


def test_workflow_transaction_step_projects_names_with_one_bounded_join():
    plan = FraudInvestigationPlanner().create_plan("C1001")
    transaction_query = next(
        step.input["query"] for step in plan.steps if step.id == "transactions"
    )

    assert "LEFT JOIN merchants AS m" in transaction_query
    assert "m.merchant_name AS merchant_name" in transaction_query
    assert "c.full_name AS customer_name" in transaction_query
    assert "WHERE t.customer_id = %s" in transaction_query


def test_complete_narrative_uses_only_recorded_facts_and_qualifies_shared_device():
    evidence = EvidenceSet(items=[
        Evidence("fraud_graph", '{"relationship":"SHARES_DEVICE_WITH"}', "graph_relationship", {"step_id": "fraud_context"}),
        Evidence("business_db", '{"alert_id":"A1"}', "structured_data", {"step_id": "alerts"}),
    ])
    result = InvestigationResult(
        Customer("C1001", "Alice"),
        findings=[
            "1 open high-severity fraud alert is associated with the customer.",
            "The customer is connected to another customer through a shared device.",
        ],
        risk_assessment="high",
        supporting_evidence=evidence,
        contributing_signals=[
            "open_high_severity_alerts",
            "shared_device_relationship",
        ],
        finding_details={
            "1 open high-severity fraud alert is associated with the customer.": {
                "classification": "recorded_observation",
                "supporting_steps": ["alerts"],
            },
            "The customer is connected to another customer through a shared device.": {
                "classification": "recorded_observation",
                "supporting_steps": ["fraud_context"],
                "interpretation": (
                    "A shared-device relationship is an investigative lead, "
                    "not proof of fraud."
                ),
            },
        },
    )

    narrative = result.as_dict()["narrative"]

    assert narrative["deterministic_assessment"] is True
    assert narrative["headline"] == "C1001 investigation completed - HIGH risk"
    assert narrative["risk_explanation"].startswith(
        "The deterministic rule assigns HIGH risk"
    )
    assert "two or more contributing signals (2 recorded)" in narrative["risk_explanation"]
    assert "at least one open high-severity alert" in narrative["risk_explanation"]
    assert narrative["key_observations"][0]["evidence_sources"] == ["business_db"]
    assert narrative["key_observations"][1]["evidence_sources"] == ["fraud_graph"]
    assert narrative["key_observations"][1]["classification"] == "recorded_observation"
    assert "not proof of fraud" in narrative["key_observations"][1]["interpretation"]
    assert narrative["recommended_follow_up"]


def test_finding_provenance_is_explicit_and_independent_of_finding_order():
    alert_finding = "An open high-severity alert was recorded."
    graph_finding = "A shared-device relationship was recorded."
    unmatched_finding = "An additional finding has no provenance association."
    result = InvestigationResult(
        Customer("C1001"),
        findings=[graph_finding, alert_finding, unmatched_finding],
        risk_assessment="high",
        supporting_evidence=EvidenceSet(items=[
            Evidence("fraud_graph", "relationship details", "graph_relationship", {"step_id": "fraud_context"}),
            Evidence("business_db", "alert details", "structured_data", {"step_id": "alerts"}),
            Evidence("unrelated_source", "unrelated details", "structured_data", {"step_id": "transactions"}),
        ]),
        contributing_signals=["shared_device_relationship", "open_high_severity_alerts"],
        finding_details={
            alert_finding: {
                "classification": "recorded_observation",
                "supporting_steps": ["alerts"],
            },
            graph_finding: {
                "classification": "recorded_observation",
                "supporting_steps": ["fraud_context"],
                "interpretation": "Investigative lead, not proof of fraud.",
            },
        },
    )

    observations = result.to_narrative()["key_observations"]

    assert observations[0]["text"] == graph_finding
    assert observations[0]["evidence_sources"] == ["fraud_graph"]
    assert observations[0]["classification"] == "recorded_observation"
    assert observations[1]["text"] == alert_finding
    assert observations[1]["evidence_sources"] == ["business_db"]
    assert observations[2] == {
        "text": unmatched_finding,
        "classification": "unclassified",
    }

    result.findings.remove(alert_finding)
    remaining = result.to_narrative()["key_observations"]
    assert [item["text"] for item in remaining] == [graph_finding, unmatched_finding]
    assert all("business_db" not in item.get("evidence_sources", []) for item in remaining)


@pytest.mark.parametrize(
    ("signals", "expected_trigger"),
    [
        (
            ["open_high_severity_alerts"],
            "at least one open high-severity alert",
        ),
        (
            ["elevated_transaction_activity", "active_investigation"],
            "two or more contributing signals (2 recorded)",
        ),
    ],
)
def test_high_risk_explanation_names_the_trigger_that_met_the_or_rule(
    signals, expected_trigger
):
    explanation = InvestigationResult(
        Customer("C1001"),
        risk_assessment="high",
        contributing_signals=signals,
    ).to_narrative()["risk_explanation"]

    assert expected_trigger in explanation


@pytest.mark.parametrize(
    ("risk", "signals", "expected_explanation"),
    [
        ("medium", ["elevated_transaction_activity"], "deterministic rule assigns MEDIUM risk"),
        ("low", [], "deterministic rule assigns LOW risk when no contributing signals are present"),
    ],
)
def test_narrative_explains_medium_and_low_deterministic_risk(
    risk, signals, expected_explanation
):
    narrative = InvestigationResult(
        Customer("C1001"),
        risk_assessment=risk,
        contributing_signals=signals,
    ).to_narrative()

    assert expected_explanation in narrative["risk_explanation"]
    assert "deterministic" in narrative["risk_explanation"].lower()


@pytest.mark.parametrize(
    ("sqlite_state", "graph_state", "expected_limitation"),
    [
        ("available", "unavailable", "customer_graph evidence is unavailable."),
        ("unavailable", "available", "SQLite evidence is unavailable."),
    ],
)
def test_partial_narrative_omits_risk_and_reports_missing_source(
    sqlite_state, graph_state, expected_limitation
):
    result = InvestigationResult(
        Customer("C1001"),
        findings=["Investigation evidence is incomplete."],
        finding_details={
            "Investigation evidence is incomplete.": {
                "classification": "source_availability",
                "supporting_steps": [],
            }
        },
        risk_assessment=None,
        status="partial",
        evidence_availability={
            "sqlite": sqlite_state,
            "neo4j": {
                "customer_graph": graph_state,
                "fraud_graph": graph_state,
            },
        },
        unavailable_resources=(
            ["customer_graph"] if graph_state == "unavailable" else []
        ),
    )

    narrative = result.to_narrative()

    assert narrative["deterministic_assessment"] is False
    assert "partial" in narrative["headline"]
    assert narrative["risk_explanation"] == (
        "No deterministic risk classification is available because required "
        "evidence is incomplete."
    )
    assert any(expected_limitation in item for item in narrative["limitations"])
    assert narrative["recommended_follow_up"]
    assert narrative["key_observations"][0]["classification"] == "source_availability"
    assert "evidence_sources" not in narrative["key_observations"][0]


def test_narrative_handles_empty_findings_without_inventing_customer_observations():
    result = InvestigationResult(
        Customer("C1001"),
        findings=[],
        contributing_signals=[],
        risk_assessment="low",
    )

    narrative = result.to_narrative()

    assert narrative["key_observations"] == []
    assert narrative["rationale"] == [
        "The investigation request was scoped to customer C1001.",
        "The workflow returned no findings.",
    ]
    assert "no contributing signals." in narrative["risk_explanation"]
    assert narrative["deterministic_assessment"] is True


def test_investigation_correlates_seeded_suspicious_signals_and_evidence():
    service, _ = make_service()

    result = service.investigate("C1001", actor="investigator")

    assert result.subject.customer_id == "C1001"
    assert result.risk_assessment == "high"
    assert {"open_high_severity_alerts", "elevated_transaction_activity", "shared_device_relationship", "active_investigation"} <= set(result.contributing_signals)
    assert result.resources_consulted == ["customer_graph", "fraud_graph", "business_db"]
    assert {"customer_graph", "fraud_graph", "business_db"} <= set(result.supporting_evidence.sources())
    observations = {
        observation["text"]: observation
        for observation in result.to_narrative()["key_observations"]
    }
    assert observations[
        "1 open high-severity fraud alert(s) are associated with the customer."
    ]["evidence_sources"] == ["business_db"]
    assert observations[
        "The customer is connected to another customer through a shared device."
    ]["evidence_sources"] == ["fraud_graph"]
    assert observations[
        "Transaction activity exceeds the deterministic investigation threshold."
    ]["classification"] == "deterministic_signal"


def test_authorization_denies_customer_graph_before_fraud_execution():
    service, fraud_graph = make_service()
    original = fraud_graph.get_neighbors
    calls = []

    def tracked(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    fraud_graph.get_neighbors = tracked

    with pytest.raises(PermissionError, match="customer_graph"):
        service.investigate("C1001", actor="support_user")

    assert calls == []


def test_unknown_customer_and_source_failure_remain_visible():
    service, _ = make_service()
    with pytest.raises(KeyError, match="Node not found"):
        service.investigate("C9999", actor="investigator")

    failing = FakeSource({"transactions": [], "alerts": [], "investigations": []})
    failing.retrieve = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("source unavailable"))
    service, _ = make_service(failing)
    with pytest.raises(RuntimeError, match="source unavailable"):
        service.investigate("C1001", actor="investigator")


def test_omitted_actor_uses_least_privileged_identity():
    service, fraud_graph = make_service()
    calls = []
    original = fraud_graph.get_neighbors
    fraud_graph.get_neighbors = lambda *args, **kwargs: (
        calls.append(args),
        original(*args, **kwargs),
    )[1]

    with pytest.raises(PermissionError, match="customer_graph"):
        service.investigate("C1001")

    assert DEFAULT_ACTOR == "support_user"
    assert calls == []
