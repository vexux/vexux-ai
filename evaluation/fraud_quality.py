"""Deterministic quality checks for bounded fraud query plans and evidence."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from typing import Any

from apps.fraud.demo import create_demo_agent
from apps.fraud.domain import FraudQueryAggregateResult, FraudQueryResult
from core.contracts.execution import AgentContext
from core.contracts.identity import SecurityContext


@dataclass
class FraudQualityResult:
    scenario_id: str
    expected_query_kind: str
    actual_query_kind: str | None
    expected_analysis_depth: str
    actual_analysis_depth: str | None
    sources: list[str]
    outcome: str | None
    passed: bool
    error: str | None = None


def _result_sources(result: FraudQueryResult | FraudQueryAggregateResult) -> list[str]:
    if isinstance(result, FraudQueryResult):
        return sorted({
            source for source in result.resources_consulted if source != "unknown"
        })
    return sorted({
        source
        for item in result.results
        for source in item.resources_consulted
        if source != "unknown"
    })


def _check_case(
    workflow: Any,
    *,
    scenario_id: str,
    query: str,
    expected_query_kind: str,
    expected_analysis_depth: str,
    expected_sources: set[str],
) -> FraudQualityResult:
    task = workflow.plan_query(query)
    if task is None:
        raise AssertionError("Fraud workflow did not claim the query.")
    if not hasattr(task, "input"):
        raise AssertionError("Expected a single bounded workflow task.")

    actual_kind = task.input.get("query_kind")
    actual_depth = task.input.get("analysis_depth")
    if actual_kind != expected_query_kind:
        raise AssertionError(
            f"Expected query kind {expected_query_kind!r}, got {actual_kind!r}."
        )
    if actual_depth != expected_analysis_depth:
        raise AssertionError(
            f"Expected analysis depth {expected_analysis_depth!r}, got {actual_depth!r}."
        )

    result = workflow.execute(
        task.input,
        AgentContext(request_id=f"fraud-quality-{scenario_id}", user_id="investigator"),
    )
    if not isinstance(result, (FraudQueryResult, FraudQueryAggregateResult)):
        raise AssertionError(f"Unexpected workflow result type: {type(result).__name__}.")
    sources = _result_sources(result)
    if not expected_sources.issubset(sources):
        raise AssertionError(
            f"Expected sources {sorted(expected_sources)!r}, got {sources!r}."
        )
    outcome = getattr(result, "outcome", "complete")
    if outcome != "complete":
        raise AssertionError(f"Expected complete retrieval, got {outcome!r}.")

    if scenario_id == "simple-device-count":
        if not isinstance(result, FraudQueryResult):
            raise AssertionError("Device count must produce a single query result.")
        if not result.calculation or result.calculation.get("value") != 1:
            raise AssertionError(
                f"Expected one connected device, got {result.calculation!r}."
            )
    elif scenario_id == "intermediate-alert-transaction-correlation":
        if not isinstance(result, FraudQueryResult) or not result.records:
            raise AssertionError("Expected alert-linked transaction records.")
        if not all(record.get("customer_id") == "C1001" for record in result.records):
            raise AssertionError("Transaction result contains another customer's data.")
        if not any(record.get("alert_id") == "AL1001" for record in result.records):
            raise AssertionError("Expected the matching customer alert in the join.")
    elif scenario_id == "complex-correlated-analysis":
        if not isinstance(result, FraudQueryAggregateResult):
            raise AssertionError("Correlated analysis must return an aggregate result.")
        if {item.query_label for item in result.results} != {
            "alert_transactions",
            "connections",
        }:
            raise AssertionError(
                f"Unexpected correlated operation results: "
                f"{[item.query_label for item in result.results]!r}."
            )
        if any(item.subject_ids != ["C1001"] for item in result.results):
            raise AssertionError("Correlated results lost customer provenance.")

    return FraudQualityResult(
        scenario_id=scenario_id,
        expected_query_kind=expected_query_kind,
        actual_query_kind=actual_kind,
        expected_analysis_depth=expected_analysis_depth,
        actual_analysis_depth=actual_depth,
        sources=sources,
        outcome=outcome,
        passed=True,
    )


def _check_customer_scope_denial(workflow: Any) -> FraudQualityResult:
    scenario_id = "customer-scope-denial"
    query = "How many devices is C1001 connected to?"
    task = workflow.plan_query(query)
    if task is None:
        raise AssertionError("Fraud workflow did not claim the scoped query.")

    graph = workflow.execution_manager.knowledge_graph_registry.get("customer_graph")
    original_get_node = graph.get_node
    reads: list[str] = []

    def tracked_get_node(node_id: str):
        reads.append(node_id)
        return original_get_node(node_id)

    graph.get_node = tracked_get_node
    try:
        try:
            workflow.execute(
                task.input,
                AgentContext(
                    request_id=f"fraud-quality-{scenario_id}",
                    user_id="investigator",
                    security_context=SecurityContext(
                        actor_id="investigator",
                        claims={
                            "customer_ids": ("C1002",),
                            "global_customer_access": False,
                        },
                    ),
                ),
            )
        except PermissionError:
            pass
        else:
            raise AssertionError("Out-of-scope customer access was not denied.")
    finally:
        graph.get_node = original_get_node

    if reads:
        raise AssertionError(f"Graph reads occurred before denial: {reads!r}.")
    return FraudQualityResult(
        scenario_id=scenario_id,
        expected_query_kind="device_count",
        actual_query_kind=task.input.get("query_kind"),
        expected_analysis_depth="simple",
        actual_analysis_depth=task.input.get("analysis_depth"),
        sources=[],
        outcome="denied",
        passed=True,
    )


def run_fraud_quality_evaluation() -> dict[str, Any]:
    """Run offline plan, retrieval, provenance, and evidence-quality checks."""
    scenarios = (
        {
            "scenario_id": "simple-device-count",
            "query": "How many devices is C1001 connected to?",
            "expected_query_kind": "device_count",
            "expected_analysis_depth": "simple",
            "expected_sources": {"customer_graph"},
        },
        {
            "scenario_id": "intermediate-alert-transaction-correlation",
            "query": "Show C1001's transactions linked to alerts",
            "expected_query_kind": "alert_transactions",
            "expected_analysis_depth": "intermediate",
            "expected_sources": {"business_db"},
        },
        {
            "scenario_id": "complex-correlated-analysis",
            "query": "Find patterns across C1001's transactions, alerts and device connections",
            "expected_query_kind": "correlated_analysis",
            "expected_analysis_depth": "complex",
            "expected_sources": {"business_db", "customer_graph"},
        },
    )
    results: list[FraudQualityResult] = []
    with create_demo_agent(enable_rag=False) as agent:
        workflow = agent.workflow_registry.get("fraud_investigation")
        for scenario in scenarios:
            try:
                results.append(_check_case(workflow, **scenario))
            except Exception as exc:
                results.append(FraudQualityResult(
                    scenario_id=scenario["scenario_id"],
                    expected_query_kind=scenario["expected_query_kind"],
                    actual_query_kind=None,
                    expected_analysis_depth=scenario["expected_analysis_depth"],
                    actual_analysis_depth=None,
                    sources=[],
                    outcome=None,
                    passed=False,
                    error=f"{type(exc).__name__}: {exc}",
                ))
        try:
            results.append(_check_customer_scope_denial(workflow))
        except Exception as exc:
            results.append(FraudQualityResult(
                scenario_id="customer-scope-denial",
                expected_query_kind="device_count",
                actual_query_kind=None,
                expected_analysis_depth="simple",
                actual_analysis_depth=None,
                sources=[],
                outcome=None,
                passed=False,
                error=f"{type(exc).__name__}: {exc}",
            ))
    passed = sum(result.passed for result in results)
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "results": [asdict(result) for result in results],
    }


def main() -> int:
    report = run_fraud_quality_evaluation()
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
