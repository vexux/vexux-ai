"""Bounded, evidence-driven fraud investigation workflow."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Any

from agent.observer import Observer
from core.audit_logger import emit
from core.contracts.audit import make_event
from core.contracts.evidence import Evidence, EvidenceSet
from core.contracts.execution import AgentContext, ExecutionResult, Plan, Task
from core.contracts.workflow import WorkflowExecutionError
from core.observability import (
    classify_error,
    duration_ms,
    log_event,
    metrics,
    timed,
)

from apps.fraud.domain import (
    FraudAggregateInvestigationResult,
    FraudComparisonResult,
    FraudQueryAggregateResult,
    FraudQueryResult,
    InvestigationResult,
)
from apps.fraud.identifiers import (
    extract_customer_ids,
    extract_unsupported_identifiers,
    is_customer_id,
)
from apps.fraud.identity import DEFAULT_ACTOR, validate_actor


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass
class InvestigationStep:
    id: str
    action: str
    resource: str | None = None
    input: dict[str, Any] = field(default_factory=dict)
    expected_output: str = ""
    depends_on: list[str] = field(default_factory=list)
    max_retries: int = 1
    status: StepStatus = StepStatus.PENDING
    attempts: int = 0
    output: Any = None
    error: str | None = None
    evidence: EvidenceSet = field(default_factory=EvidenceSet)

    def as_task(self) -> Task:
        capability = "retrieval" if self.action == "retrieve" else "tool"
        return Task(
            id=self.id,
            description=self.expected_output or self.action,
            input=self.input,
            metadata={"capability": capability, "resource": self.resource},
            depends_on=list(self.depends_on),
        )


@dataclass
class InvestigationPlan:
    goal: str
    subject_id: str
    steps: list[InvestigationStep]
    max_steps: int = 10
    max_replans: int = 2

    def validate(self) -> None:
        if not self.goal.strip() or not self.subject_id.strip():
            raise ValueError("Investigation plan requires a goal and subject_id.")
        if len(self.steps) > self.max_steps:
            raise ValueError("Investigation plan exceeds maximum step limit.")
        ids = {step.id for step in self.steps}
        if len(ids) != len(self.steps):
            raise ValueError("Investigation plan contains duplicate step ids.")
        for step in self.steps:
            if step.max_retries < 0 or any(dep not in ids for dep in step.depends_on):
                raise ValueError(f"Invalid dependencies for step '{step.id}'.")
        self._assert_acyclic()

    def _assert_acyclic(self) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()
        by_id = {step.id: step for step in self.steps}

        def visit(step_id: str) -> None:
            if step_id in visiting:
                raise ValueError("Investigation plan contains a dependency cycle.")
            if step_id in visited:
                return
            visiting.add(step_id)
            for dependency in by_id[step_id].depends_on:
                visit(dependency)
            visiting.remove(step_id)
            visited.add(step_id)

        for step in by_id:
            visit(step)


class FraudInvestigationPlanner:
    """Deterministic planner for the bounded fraud investigation DAG."""

    def __init__(self, max_steps: int = 10, max_replans: int = 2, max_retries_per_step: int = 1):
        self.max_steps = max_steps
        self.max_replans = max_replans
        self.max_retries_per_step = max_retries_per_step

    def create_plan(self, customer_id: str, goal: str | None = None) -> InvestigationPlan:
        if not isinstance(customer_id, str) or not customer_id.strip():
            raise ValueError("customer_id must be a non-empty string.")
        customer_id = customer_id.strip()
        plan = InvestigationPlan(
            goal=goal or f"Investigate {customer_id} for suspicious activity.",
            subject_id=customer_id,
            max_steps=self.max_steps,
            max_replans=self.max_replans,
            steps=[
                InvestigationStep(
                    "resolve_subject", "retrieve", "customer_graph",
                    {"query": f"Resolve customer {customer_id}", "source": "customer_graph",
                     "operation": "get_node", "params": {"node_id": customer_id}},
                    "customer subject", max_retries=self.max_retries_per_step,
                ),
                InvestigationStep(
                    "customer_context", "retrieve", "customer_graph",
                    {"query": f"Retrieve customer graph context for {customer_id}", "source": "customer_graph",
                     "operation": "get_neighbors", "params": {"node_id": customer_id, "direction": "both"}},
                    "customer relationships", ["resolve_subject"], self.max_retries_per_step,
                ),
                InvestigationStep(
                    "transactions", "retrieve", "business_db",
                    {
                        "query": (
                            "SELECT t.transaction_id, t.account_id, t.customer_id, "
                            "t.merchant_id, m.merchant_name AS merchant_name, "
                            "c.full_name AS customer_name, t.amount, t.currency, "
                            "t.occurred_at, t.status FROM transactions AS t "
                            "LEFT JOIN merchants AS m ON m.merchant_id = t.merchant_id "
                            "LEFT JOIN customers AS c ON c.customer_id = t.customer_id "
                            "WHERE t.customer_id = %s ORDER BY t.occurred_at"
                        ),
                        "source": "business_db",
                        "parameters": (customer_id,),
                    },
                    "transactions", max_retries=self.max_retries_per_step,
                ),
                InvestigationStep(
                    "alerts", "retrieve", "business_db",
                    {"query": "SELECT alert_id, customer_id, transaction_id, alert_type, severity, status "
                              "FROM fraud_alerts WHERE customer_id = %s ORDER BY created_at",
                     "source": "business_db", "parameters": (customer_id,)},
                    "fraud alerts", max_retries=self.max_retries_per_step,
                ),
                InvestigationStep(
                    "investigations", "retrieve", "business_db",
                    {"query": "SELECT investigation_id, customer_id, fraud_case_id, status "
                              "FROM investigations WHERE customer_id = %s ORDER BY opened_at",
                     "source": "business_db", "parameters": (customer_id,)},
                    "investigation records", max_retries=self.max_retries_per_step,
                ),
                InvestigationStep(
                    "fraud_context", "retrieve", "fraud_graph",
                    {"query": f"Retrieve fraud graph context for {customer_id}", "source": "fraud_graph",
                     "operation": "get_neighbors", "params": {"node_id": customer_id, "direction": "both"}},
                    "fraud relationships", ["customer_context"], self.max_retries_per_step,
                ),
            ],
        )
        plan.validate()
        return plan


class FraudInvestigationWorkflow:
    """Execute a deterministic fraud plan through the existing execution path."""

    name = "fraud_investigation"
    description = "Investigate a customer for suspicious activity using registered fraud resources."
    input_schema = {"type": "object", "required": ["query", "customer_id"]}

    def __init__(
        self,
        investigation_service,
        execution_manager,
        resource_router=None,
        planner=None,
        max_steps: int = 10,
        max_replans: int = 2,
        max_retries_per_step: int = 1,
    ):
        if min(max_steps, max_replans, max_retries_per_step) < 0:
            raise ValueError("Workflow bounds must not be negative.")
        self.service = investigation_service
        self.execution_manager = execution_manager
        self.resource_router = resource_router
        self.planner = planner or FraudInvestigationPlanner(
            max_steps=max_steps,
            max_replans=max_replans,
            max_retries_per_step=max_retries_per_step,
        )
        self.observer = Observer()
        self.max_steps = max_steps
        self.max_replans = max_replans
        self.max_retries_per_step = max_retries_per_step

    def execute(
        self, workflow_input: dict[str, Any], context: AgentContext
    ) -> InvestigationResult | FraudQueryResult | FraudQueryAggregateResult | FraudComparisonResult | FraudAggregateInvestigationResult:
        try:
            actor = validate_actor(
                DEFAULT_ACTOR if context.user_id is None else context.user_id
            )
        except ValueError as exc:
            raise PermissionError("Actor identity is not registered.") from exc
        try:
            query_kind = workflow_input.get("query_kind", "investigation")
            if query_kind == "unsupported_identifier":
                unsupported = workflow_input.get("unsupported_entities", [])
                raise WorkflowExecutionError(
                    "The request contains identifier(s) that are not supported customer IDs: "
                    + ", ".join(str(item) for item in unsupported)
                    + ". Customer IDs must use the C#### format.",
                    terminal=True,
                    retryable=False,
                    authoritative=True,
                    failure_category="unsupported_identifier",
                )
            if query_kind in {"investigation", "comparison"}:
                for resource_type, resource_name in (
                    ("knowledge_graph", "customer_graph"),
                    ("knowledge_graph", "fraud_graph"),
                    ("knowledge_source", "business_db"),
                ):
                    self.service._authorize(actor, resource_type, resource_name)
            if query_kind == "comparison":
                customer_ids = list(dict.fromkeys(
                    str(item).upper()
                    for item in workflow_input["customer_ids"]
                    if str(item).strip()
                ))
                if any(not is_customer_id(str(item)) for item in customer_ids):
                    raise WorkflowExecutionError(
                        "Comparison contains an unsupported customer identifier.",
                        terminal=True,
                        retryable=False,
                        authoritative=True,
                        failure_category="unsupported_identifier",
                    )
                results = []
                unresolved = []
                for requested_id in customer_ids:
                    try:
                        results.append(self.run(
                            requested_id,
                            actor=actor,
                            request_id=context.request_id,
                            security_context=context.security_context,
                        ))
                    except (WorkflowExecutionError, RuntimeError) as exc:
                        if (
                            getattr(exc, "failure_category", None) == "not_found"
                            or "Node not found:" in str(exc)
                        ):
                            unresolved.append(requested_id)
                            continue
                        raise
                return FraudComparisonResult(results, customer_ids, unresolved)
            if query_kind == "investigation":
                customer_ids = workflow_input.get("customer_ids")
                if not isinstance(customer_ids, list):
                    customer_ids = [workflow_input["customer_id"]]
                customer_ids = list(dict.fromkeys(str(item).upper() for item in customer_ids if str(item).strip()))
                unsupported = [item for item in customer_ids if not is_customer_id(item)]
                if unsupported:
                    raise WorkflowExecutionError(
                        "Unsupported customer identifier format. Expected customer IDs such as C1001.",
                        terminal=True,
                        retryable=False,
                        authoritative=True,
                        failure_category="unsupported_identifier",
                    )
                if len(customer_ids) == 1:
                    result = self.run(
                        customer_ids[0],
                        actor=actor,
                        request_id=context.request_id,
                        security_context=context.security_context,
                    )
                    if re.search(
                        r"\bwhy\b.*\brisk\b",
                        str(workflow_input.get("query", "")),
                        re.IGNORECASE,
                    ):
                        result.requires_synthesis = True
                    return result
                results = []
                unresolved = []
                for customer_id in customer_ids:
                    try:
                        results.append(self.run(
                            customer_id,
                            actor=actor,
                            request_id=context.request_id,
                            security_context=context.security_context,
                        ))
                    except WorkflowExecutionError as exc:
                        if exc.failure_category == "not_found":
                            unresolved.append(customer_id)
                        else:
                            raise
                    except RuntimeError as exc:
                        if "Node not found:" in str(exc):
                            unresolved.append(customer_id)
                        else:
                            raise
                return FraudAggregateInvestigationResult(
                    requested_entities=customer_ids,
                    resolved_entities=[result.subject.customer_id for result in results],
                    unresolved_entities=unresolved,
                    results=results,
                    unsupported_entities=[
                        str(item).upper()
                        for item in workflow_input.get("unsupported_entities", [])
                    ],
                )
            if query_kind == "risk_assessment":
                customer_ids = workflow_input.get("customer_ids")
                if not isinstance(customer_ids, list):
                    customer_ids = [workflow_input.get("customer_id")]
                customer_ids = list(dict.fromkeys(
                    str(item).upper()
                    for item in customer_ids
                    if item is not None and str(item).strip()
                ))
                if len(customer_ids) != 1 or not is_customer_id(customer_ids[0]):
                    raise WorkflowExecutionError(
                        "Risk assessment requires one supported customer ID.",
                        terminal=True,
                        retryable=False,
                        authoritative=True,
                        failure_category="unsupported_identifier",
                    )
                return self.service.get_risk_assessment(
                    customer_ids[0],
                    actor=actor,
                )
            if query_kind == "correlated_analysis":
                customer_id = workflow_input.get("customer_id")
                if not is_customer_id(str(customer_id or "")):
                    raise WorkflowExecutionError(
                        "Correlated analysis requires a supported customer ID.",
                        terminal=True,
                        retryable=False,
                        authoritative=True,
                        failure_category="unsupported_identifier",
                    )
                for resource_type, resource_name in (
                    ("knowledge_graph", "customer_graph"),
                    ("knowledge_source", "business_db"),
                ):
                    self.service._authorize(actor, resource_type, resource_name)
                return self._run_correlated_analysis(
                    str(customer_id).upper(),
                    workflow_input,
                    context,
                )
            if query_kind in {
                "transactions",
                "alerts",
                "accounts",
                "connections",
                "device_count",
                "timeline",
                "alert_transactions",
            }:
                customer_ids = workflow_input.get("customer_ids")
                if not isinstance(customer_ids, list):
                    customer_ids = [workflow_input.get("customer_id")]
                customer_ids = list(dict.fromkeys(
                    str(item).upper()
                    for item in customer_ids
                    if item is not None and str(item).strip()
                ))
                if not customer_ids or any(
                    not is_customer_id(customer_id) for customer_id in customer_ids
                ):
                    raise WorkflowExecutionError(
                        "Targeted fraud queries require supported customer IDs in the C#### format.",
                        terminal=True,
                        retryable=False,
                        authoritative=True,
                        failure_category="unsupported_identifier",
                    )

                unsupported = [
                    str(item).upper()
                    for item in workflow_input.get("unsupported_entities", [])
                ]
                results = []
                unresolved = []
                for requested_id in customer_ids:
                    try:
                        result = self._run_resource_query(
                            {
                                **workflow_input,
                                "customer_id": requested_id,
                                "customer_ids": [requested_id],
                            },
                            context,
                        )
                        results.append(result)
                    except (WorkflowExecutionError, RuntimeError) as exc:
                        if (
                            getattr(exc, "failure_category", None) == "not_found"
                            or "Node not found:" in str(exc)
                        ):
                            unresolved.append(requested_id)
                            continue
                        raise

                if len(customer_ids) == 1 and not unresolved:
                    results[0].unsupported_entities = unsupported
                    return results[0]
                return FraudQueryAggregateResult(
                    requested_entities=customer_ids,
                    results=results,
                    unresolved_entities=unresolved,
                    unsupported_entities=unsupported,
                )
            return self._run_resource_query(workflow_input, context)
        except PermissionError:
            raise
        except WorkflowExecutionError:
            raise
        except Exception as exc:
            if "Node not found:" in str(exc):
                raise WorkflowExecutionError(
                    "The requested customer was not found in the authoritative customer graph.",
                    terminal=True,
                    retryable=False,
                    authoritative=True,
                    failure_category="not_found",
                ) from exc
            raise WorkflowExecutionError(
                "Fraud investigation could not be completed because the required "
                "fraud data source is unavailable.",
                terminal=True,
                retryable=False,
                authoritative=True,
                failure_category="infrastructure",
            ) from exc

    def _run_resource_query(
        self, workflow_input: dict[str, Any], context: AgentContext
    ) -> FraudQueryResult:
        customer_id = workflow_input["customer_id"]
        query_kind = workflow_input["query_kind"]
        source = "customer_graph" if query_kind in {"connections", "device_count"} else "business_db"
        if query_kind == "transactions":
            query = (
                "SELECT transaction_id, account_id, customer_id, merchant_id, "
                "amount, status, occurred_at FROM transactions "
                "WHERE customer_id = %s ORDER BY occurred_at DESC LIMIT 50"
            )
        elif query_kind == "alerts":
            query = (
                "SELECT alert_id, customer_id, transaction_id, alert_type, "
                "severity, status, created_at FROM fraud_alerts "
                "WHERE customer_id = %s ORDER BY created_at DESC LIMIT 50"
            )
        elif query_kind == "accounts":
            query = (
                "SELECT account_id, customer_id "
                "FROM accounts WHERE customer_id = %s ORDER BY account_id LIMIT 50"
            )
        elif query_kind == "alert_transactions":
            query = (
                "SELECT a.alert_id, a.transaction_id, a.customer_id, "
                "a.alert_type, a.severity, a.status AS alert_status, "
                "a.created_at AS alert_created_at, t.account_id, t.merchant_id, "
                "t.amount, t.currency, t.status AS transaction_status, "
                "t.occurred_at FROM fraud_alerts AS a "
                "JOIN transactions AS t ON t.transaction_id = a.transaction_id "
                "AND t.customer_id = a.customer_id "
                "WHERE a.customer_id = %s "
                "ORDER BY a.created_at DESC, t.occurred_at DESC LIMIT 50"
            )
        elif query_kind == "timeline":
            query = (
                "SELECT 'transaction' AS record_type, NULL AS alert_id, "
                "transaction_id, customer_id, occurred_at AS event_time, "
                "amount, status, account_id, merchant_id, NULL AS alert_type, "
                "NULL AS severity FROM transactions WHERE customer_id = %s "
                "UNION ALL SELECT 'alert' AS record_type, alert_id, "
                "transaction_id, customer_id, created_at AS event_time, "
                "NULL AS amount, status, NULL AS account_id, NULL AS merchant_id, "
                "alert_type, severity FROM fraud_alerts WHERE customer_id = %s "
                "ORDER BY event_time, record_type, transaction_id LIMIT 100"
            )
        else:
            query = f"Retrieve {query_kind} for {customer_id}"
        is_graph_query = query_kind in {"connections", "device_count"}
        graph_operation = "get_neighbors"
        if query_kind == "device_count":
            resolve_step = InvestigationStep(
                id="resolve_device_count_subject",
                action="retrieve",
                resource="customer_graph",
                input={
                    "query": f"Resolve customer {customer_id}",
                    "source": "customer_graph",
                    "operation": "get_node",
                    "params": {"node_id": customer_id},
                },
                expected_output=f"Customer {customer_id}",
                max_retries=self.max_retries_per_step,
            )
            self._execute_step(resolve_step, context)
        step = InvestigationStep(
            id=f"query_{query_kind}",
            action="retrieve",
            resource=(
                "customer_graph"
                if query_kind in {"connections", "device_count"}
                else source
            ),
            input=(
                {
                    "query": query,
                    "source": "customer_graph",
                    "operation": graph_operation,
                    "params": {"node_id": customer_id, "direction": "both"},
                }
                if is_graph_query
                else {
                    "query": query,
                    "source": source,
                    "parameters": (
                        (customer_id, customer_id)
                        if query_kind == "timeline"
                        else (customer_id,)
                    ),
                }
            ),
            expected_output=f"{query_kind} for {customer_id}",
            max_retries=self.max_retries_per_step,
        )
        self._execute_step(step, context)
        records = self._results(step.output)
        calculation = None
        if query_kind == "device_count":
            devices = {}
            for item in records:
                relationship = item.get("relationship") or {}
                node = item.get("node") or {}
                properties = node.get("properties") or {}
                node_id = node.get("id") or properties.get("device_id")
                if (
                    str(relationship.get("type", "")).upper() == "USES"
                    and str(node.get("label", "")).lower() == "device"
                    and node_id
                ):
                    devices[str(node_id)] = item
            records = list(devices.values())
            calculation = {
                "name": "distinct_connected_devices",
                "value": len(devices),
                "basis": "Distinct Device nodes connected by USES relationships.",
            }
        elif query_kind == "timeline":
            transaction_count = sum(
                item.get("record_type") == "transaction" for item in records
            )
            alert_count = sum(
                item.get("record_type") == "alert" for item in records
            )
            calculation = {
                "name": "chronological_event_window",
                "event_count": len(records),
                "transaction_count": transaction_count,
                "alert_count": alert_count,
                "first_event": records[0].get("event_time") if records else None,
                "last_event": records[-1].get("event_time") if records else None,
                "basis": (
                    "Chronologically ordered transaction and alert records; "
                    "no causal relationship is inferred."
                ),
            }
        return FraudQueryResult(
            subject_ids=[customer_id],
            query_label=query_kind,
            records=records,
            resources_consulted=[
                "customer_graph" if is_graph_query else source
            ],
            calculation=calculation,
            analysis_depth=workflow_input.get("analysis_depth", "simple"),
        )

    def _run_correlated_analysis(
        self,
        customer_id: str,
        workflow_input: dict[str, Any],
        context: AgentContext,
    ) -> FraudQueryAggregateResult:
        operations = workflow_input.get("operations")
        allowed_operations = {
            "transactions",
            "alerts",
            "connections",
            "alert_transactions",
        }
        if not isinstance(operations, list) or not operations or any(
            operation not in allowed_operations for operation in operations
        ):
            raise WorkflowExecutionError(
                "Correlated analysis requires supported, bounded operations.",
                terminal=True,
                retryable=False,
                authoritative=True,
                failure_category="invalid_plan",
            )

        steps = [
            InvestigationStep(
                "resolve_analysis_subject",
                "retrieve",
                "customer_graph",
                {
                    "query": f"Resolve customer {customer_id}",
                    "source": "customer_graph",
                    "operation": "get_node",
                    "params": {"node_id": customer_id},
                },
                "customer subject",
                max_retries=self.max_retries_per_step,
            )
        ]
        step_specs = {
            "transactions": (
                "analysis_transactions",
                "business_db",
                {
                    "query": (
                        "SELECT transaction_id, account_id, customer_id, "
                        "merchant_id, amount, status, occurred_at "
                        "FROM transactions WHERE customer_id = %s "
                        "ORDER BY occurred_at DESC LIMIT 50"
                    ),
                    "source": "business_db",
                    "parameters": (customer_id,),
                },
            ),
            "alerts": (
                "analysis_alerts",
                "business_db",
                {
                    "query": (
                        "SELECT alert_id, customer_id, transaction_id, "
                        "alert_type, severity, status, created_at "
                        "FROM fraud_alerts WHERE customer_id = %s "
                        "ORDER BY created_at DESC LIMIT 50"
                    ),
                    "source": "business_db",
                    "parameters": (customer_id,),
                },
            ),
            "alert_transactions": (
                "analysis_alert_transactions",
                "business_db",
                {
                    "query": (
                        "SELECT a.alert_id, a.transaction_id, a.customer_id, "
                        "a.alert_type, a.severity, a.status AS alert_status, "
                        "a.created_at AS alert_created_at, t.amount, "
                        "t.status AS transaction_status, t.occurred_at "
                        "FROM fraud_alerts AS a JOIN transactions AS t "
                        "ON t.transaction_id = a.transaction_id "
                        "AND t.customer_id = a.customer_id "
                        "WHERE a.customer_id = %s "
                        "ORDER BY a.created_at DESC LIMIT 50"
                    ),
                    "source": "business_db",
                    "parameters": (customer_id,),
                },
            ),
            "connections": (
                "analysis_connections",
                "customer_graph",
                {
                    "query": f"Retrieve customer relationships for {customer_id}",
                    "source": "customer_graph",
                    "operation": "get_neighbors",
                    "params": {"node_id": customer_id, "direction": "both"},
                },
            ),
        }
        operation_steps: dict[str, str] = {}
        for operation in dict.fromkeys(operations):
            step_id, resource, task_input = step_specs[operation]
            operation_steps[step_id] = operation
            steps.append(
                InvestigationStep(
                    step_id,
                    "retrieve",
                    resource,
                    task_input,
                    f"{operation} for {customer_id}",
                    ["resolve_analysis_subject"],
                    self.max_retries_per_step,
                )
            )

        plan = InvestigationPlan(
            goal=f"Correlate requested evidence for {customer_id}",
            subject_id=customer_id,
            steps=steps,
            max_steps=min(10, len(steps)),
            max_replans=0,
        )
        plan.validate()
        outputs: dict[str, Any] = {}
        failures: dict[str, str] = {}
        results: list[FraudQueryResult] = []

        for step in plan.steps:
            if any(dependency not in outputs for dependency in step.depends_on):
                raise RuntimeError(
                    f"Correlated analysis step '{step.id}' has an unresolved dependency."
                )
            try:
                self._execute_step(step, context)
            except PermissionError:
                raise
            except RuntimeError as exc:
                if step.id == "resolve_analysis_subject":
                    raise
                failures[step.resource or step.id] = classify_error(str(exc))
                continue
            outputs[step.id] = step.output
            operation = operation_steps.get(step.id)
            if operation is None:
                continue
            results.append(
                FraudQueryResult(
                    subject_ids=[customer_id],
                    query_label=operation,
                    records=self._results(step.output),
                    resources_consulted=[step.resource or "unknown"],
                    analysis_depth="complex",
                )
            )

        return FraudQueryAggregateResult(
            requested_entities=[customer_id],
            results=results,
            source_failures=failures,
            analysis_depth="complex",
        )

    def plan_query(
        self, query: str, customer_id: str | None = None
    ) -> Task | Plan | None:
        customer_ids = extract_customer_ids(query, customer_id)
        unsupported_ids = extract_unsupported_identifiers(query, customer_id)
        normalized = query.lower()

        explicit_policy = bool(re.search(
            r"\b(?:policy|guidelines?|guidance|under our guidelines|under the guidelines)\b",
            normalized,
        ))
        comprehensive_intent = bool(re.search(
            r"\b(?:comprehensive|complete|full|entire|all available)\b.*"
            r"\b(?:investigat(?:e|ion|ing)|fraud assessment|suspicious activity|analysis)\b|"
            r"\b(?:investigat(?:e|ion|ing)|analy[sz]e)\b.*"
            r"\b(?:comprehensive|complete|full|entire|all available)\b",
            normalized,
        ))
        investigation_intent = bool(re.search(
            r"\b(?:investigat(?:e|ion|ing)|suspicious activity|fraud assessment|"
            r"assess fraud|fraud score)\b",
            normalized,
        )) or comprehensive_intent
        comparison_intent = bool(re.search(r"\bcompare|comparison\b", normalized))
        complex_analysis_intent = bool(re.search(
            r"\b(?:pattern\w*|correlat\w*|across|combined|timeline|chronolog\w*|sequence)\b",
            normalized,
        ))
        target_patterns = (
            (
                "risk_assessment",
                r"\b(?:risk(?:\s+level)?|how risky|risk assessment|risk score|risk is)\b",
            ),
            ("timeline", r"\b(?:timeline|chronolog\w*|sequence|over time)\b"),
            (
                "alert_transactions",
                r"\b(?:transactions?.*(?:linked|associated|flagged).*(?:alerts?)|"
                r"alerts?.*(?:linked|associated).*(?:transactions?))\b",
            ),
            ("device_count", r"\b(?:how many|which|what)\b.*\bdevices?\b|\bdevice count\b|\bcount\b.*\bdevices?\b|\b(?:connected|linked|associated)\b.*\bdevices?\b"),
            ("transactions", r"\btransactions?\b"),
            ("alerts", r"\balerts?\b"),
            ("accounts", r"\baccounts?\b"),
            (
                "connections",
                r"\bconnections?\b|\brelationships?\b|shared[- ]devices?|"
                r"connected to\b",
            ),
        )
        targeted_kind = next(
            (
                kind
                for kind, pattern in target_patterns
                if re.search(pattern, normalized)
            ),
            None,
        )

        # A policy question mentioning an example customer is still policy-only
        # unless operational evidence or a full investigation was requested.
        if (
            explicit_policy
            and not investigation_intent
            and targeted_kind is None
            and not comparison_intent
            and not complex_analysis_intent
        ):
            policy_task = self._policy_query_task(query)
            if policy_task is not None:
                return policy_task

        if not customer_ids:
            policy_task = self._policy_query_task(query)
            if policy_task is not None:
                return policy_task

        has_customer_intent = (
            investigation_intent
            or comparison_intent
            or targeted_kind is not None
            or complex_analysis_intent
        )
        if not customer_ids and unsupported_ids and has_customer_intent:
            return Task(
                id="task-1",
                description="Reject unsupported entity identifiers",
                input={
                    "workflow": self.name,
                    "query": query,
                    "customer_id": unsupported_ids[0],
                    "query_kind": "unsupported_identifier",
                    "unsupported_entities": unsupported_ids,
                },
                metadata={"capability": "workflow", "workflow": self.name},
            )

        if comparison_intent:
            query_kind = "comparison" if len(customer_ids) >= 2 else "clarification_required"
        elif re.search(r"\bwhy\b.*\brisk\b", normalized, re.I):
            query_kind = "investigation"
        elif targeted_kind == "risk_assessment":
            query_kind = "risk_assessment" if customer_ids else "clarification_required"
        elif comprehensive_intent:
            query_kind = "investigation"
        elif investigation_intent:
            query_kind = "investigation"
        elif not explicit_policy and customer_ids and re.search(
            r"\b(?:unusual|suspicious|anomal(?:y|ies)|transaction patterns?)\b",
            normalized,
        ):
            query_kind = "correlated_analysis"
        elif customer_ids and re.search(
            r"\b(?:timeline|chronolog\w*|sequence|over time)\b",
            normalized,
        ):
            query_kind = "timeline"
        elif complex_analysis_intent and customer_ids:
            query_kind = "correlated_analysis"
        elif targeted_kind is not None:
            query_kind = targeted_kind if customer_ids else "clarification_required"
        elif complex_analysis_intent:
            query_kind = "clarification_required"
        else:
            query_kind = None

        if query_kind is not None:
            if query_kind == "clarification_required":
                return Task(
                    id="task-1",
                    description="Clarify the customer identifier required for this request",
                    input={
                        "workflow": self.name,
                        "query": query,
                        "query_kind": "clarification_required",
                        "unsupported_entities": unsupported_ids,
                    },
                    metadata={"capability": "workflow", "workflow": self.name},
                )
            analysis_depth = (
                "complex"
                if query_kind in {"correlated_analysis", "timeline"}
                else "intermediate"
                if query_kind in {"comparison", "alert_transactions", "connections"}
                else "simple"
            )
            inputs: dict[str, Any] = {
                "workflow": self.name,
                "query": query,
                "query_kind": query_kind,
                "customer_ids": customer_ids,
                "unsupported_entities": unsupported_ids,
                "analysis_depth": analysis_depth,
            }
            if query_kind == "correlated_analysis":
                mentions_transactions = bool(re.search(r"\btransactions?\b", normalized))
                mentions_alerts = bool(re.search(r"\balerts?\b", normalized))
                mentions_connections = bool(
                    re.search(r"\b(?:devices?|connections?|relationships?)\b", normalized)
                )
                if mentions_transactions and mentions_alerts:
                    operations = ["alert_transactions"]
                else:
                    operations = []
                    if mentions_transactions:
                        operations.append("transactions")
                    if mentions_alerts:
                        operations.append("alerts")
                    if mentions_connections:
                        operations.append("connections")
                    if not operations:
                        operations = ["transactions", "alerts", "connections"]
                if mentions_connections and "connections" not in operations:
                    operations.append("connections")
                inputs["operations"] = operations
            if customer_ids:
                inputs["customer_id"] = customer_ids[0]
            workflow_task = Task(
                id="task-1",
                description=f"Retrieve deterministic {query_kind} information",
                input=inputs,
                metadata={"capability": "workflow", "workflow": self.name},
            )
            return self._with_policy_context(query, workflow_task)

        detail_request = re.search(
            r"\bfind\b.*\b(?:details?|information|records?)\b",
            query,
            re.IGNORECASE,
        )
        if not investigation_intent and detail_request is None:
            return None
        if not customer_ids:
            return Task(
                id="task-1",
                description="Clarify the customer identifier required for investigation",
                input={
                    "workflow": self.name,
                    "query": query,
                    "query_kind": "clarification_required",
                    "unsupported_entities": unsupported_ids,
                },
                metadata={"capability": "workflow", "workflow": self.name},
            )
        workflow_task = Task(
            id="task-1",
            description="Run the registered investigation workflow",
            input={
                "workflow": self.name,
                "query": query,
                "customer_id": customer_ids[0],
                "customer_ids": customer_ids,
                "unsupported_entities": unsupported_ids,
                "query_kind": "investigation",
            },
            metadata={"capability": "workflow", "workflow": self.name},
        )
        return self._with_policy_context(query, workflow_task)

    @staticmethod
    def _policy_query_task(query: str) -> Task | None:
        if not re.search(
            r"\b(?:what is|what are|what does|what should|what about|what evidence|"
            r"how should|why|define|explain|describe)\b|"
            r"\bwhat\b.*\b(?:policy|guidelines?)\b",
            query,
            re.IGNORECASE,
        ):
            return None
        if not re.search(
            r"\b(?:fraud|investigat|alert|transaction|velocity|shared|device|"
            r"evidence|escalat|monitoring)\w*\b",
            query,
            re.IGNORECASE,
        ):
            return None

        policy_query = re.sub(r"\b[A-Z]\d+\b", "", query, flags=re.IGNORECASE)
        return Task(
            id="task-1",
            description="Retrieve fraud policy and domain reference guidance",
            input={"query": policy_query.strip()},
            metadata={"capability": "retrieval"},
        )

    @staticmethod
    def _with_policy_context(query: str, workflow_task: Task) -> Task | Plan:
        clauses = re.split(r",?\s+(?:and|also)\s+", query, maxsplit=1, flags=re.IGNORECASE)
        if len(clauses) >= 2:
            policy_clause = clauses[1]
        else:
            policy_match = re.search(
                r"\b(?:using|according to|under)\b(.+)$",
                query,
                re.IGNORECASE,
            )
            if policy_match is None:
                return workflow_task
            policy_clause = policy_match.group(1)
        policy_clause = re.sub(
            r"\b[A-Z]\d+\b", "", policy_clause, flags=re.IGNORECASE
        ).strip()
        if not re.search(
            r"\b(?:explain|what does|what should|how should|why|define|"
            r"policy|guidelines?|guidance|under our guidelines)\b",
            policy_clause,
            re.IGNORECASE,
        ) or not re.search(
            r"\b(?:alert|device|evidence|escalat|guideline|investigation|"
            r"monitoring|policy|transaction|velocity)\w*\b",
            policy_clause,
            re.IGNORECASE,
        ):
            return workflow_task

        policy_query = re.sub(
            r"\b[A-Z]\d+\b", "", query, flags=re.IGNORECASE
        ).strip()
        return Plan(
            tasks=[
                workflow_task,
                Task(
                    id="policy-context",
                    description="Retrieve general fraud reference guidance",
                    input={"query": policy_query},
                    metadata={"capability": "retrieval"},
                    depends_on=[workflow_task.id],
                ),
            ]
        )

    def create_plan(self, customer_id: str, goal: str | None = None) -> InvestigationPlan:
        return self.planner.create_plan(customer_id, goal)

    @staticmethod
    def _audit(event_type: str, request_id: str, **kwargs: Any) -> None:
        emit(make_event(event_type=event_type, request_id=request_id, **kwargs))

    @staticmethod
    def _results(output: dict[str, Any] | None) -> list[dict[str, Any]]:
        return list((output or {}).get("results") or [])

    @staticmethod
    def _has_suspicious_relationship(output: dict[str, Any] | None) -> bool:
        for item in (output or {}).get("results", []):
            relationship = item.get("relationship", {})
            if str(relationship.get("type", "")).upper() in {
                "SHARES_DEVICE_WITH", "SHARED_DEVICE", "LINKED_TO",
            }:
                return True
        return False

    def _execute_step(self, step: InvestigationStep, context: AgentContext) -> None:
        step.status = StepStatus.RUNNING
        start = timed()
        if self.resource_router is not None and step.resource is not None:
            selected = {item.name for item in self.resource_router.select(step.resource)}
            if step.resource not in selected:
                raise RuntimeError(f"Investigation resource is not registered: {step.resource}")
        task = step.as_task()
        for attempt in range(step.max_retries + 1):
            step.attempts += 1
            result: ExecutionResult = self.execution_manager.execute(task, context)
            observation = self.observer.observe(result, task)
            if isinstance(result.metadata, dict) and result.metadata.get(
                "authorization_denied"
            ):
                step.status = StepStatus.FAILED
                step.error = observation.error or "authorization denied"
                raise PermissionError(
                    "The requested fraud resource is not authorized."
                )
            if observation.success or (
                result.error == "No sufficiently relevant retrieval context found"
                and isinstance(result.output, dict)
                and result.output.get("results") == []
            ):
                step.status = StepStatus.SUCCEEDED
                step.output = result.output or {"results": []}
                step.evidence.add(Evidence(
                    step.resource or "workflow",
                    json.dumps(step.output, sort_keys=True, default=str),
                    "workflow_observation",
                    {"step_id": step.id, "attempt": step.attempts},
                ))
                metrics.increment("resource_executions")
                log_event(
                    "investigation.step.completed",
                    request_id=context.request_id,
                    actor=context.user_id,
                    operation=step.action,
                    resource=step.resource,
                    status="completed",
                    duration_ms=duration_ms(start),
                    retry_count=step.attempts - 1,
                )
                return
            step.error = observation.error or "step execution failed"
            self._audit("step_execution", context.request_id, task_id=step.id, status="failed",
                        resource_name=step.resource, duration_ms=duration_ms(start),
                        metadata={"attempt": step.attempts, "error_class": classify_error(step.error)})
            metrics.increment("resource_execution_failures")
            if attempt < step.max_retries:
                metrics.increment("retries")
                self._audit("step_retry", context.request_id, task_id=step.id, status="retrying")
                log_event(
                    "investigation.step.retry",
                    request_id=context.request_id,
                    actor=context.user_id,
                    operation=step.action,
                    resource=step.resource,
                    status="retrying",
                    retry_count=step.attempts,
                    error_class=classify_error(step.error),
                )
        step.status = StepStatus.FAILED
        metrics.increment("retry_exhausted")
        log_event(
            "investigation.step.failed",
            request_id=context.request_id,
            actor=context.user_id,
            operation=step.action,
            resource=step.resource,
            status="failed",
            duration_ms=duration_ms(start),
            retry_count=step.attempts - 1,
            error_class=classify_error(step.error),
        )
        raise RuntimeError(f"Investigation step '{step.id}' failed: {step.error}")

    def run(
        self,
        customer_id: str,
        actor: str = DEFAULT_ACTOR,
        request_id: str | None = None,
        security_context=None,
    ) -> InvestigationResult:
        plan = self.create_plan(customer_id)
        correlation_id = request_id or str(uuid.uuid4())
        context = AgentContext(
            request_id=correlation_id,
            user_id=actor,
            security_context=security_context,
        )
        self._audit("investigation_started", correlation_id, status="started",
                    metadata={"subject_id": customer_id, "goal": plan.goal})
        self._audit("plan_created", correlation_id, status="created",
                    metadata={"step_count": len(plan.steps), "max_replans": plan.max_replans})
        start = timed()
        outputs: dict[str, Any] = {}
        replans = 0
        graph_availability = {
            "customer_graph": "not_checked",
            "fraud_graph": "not_checked",
        }
        try:
            index = 0
            while index < len(plan.steps):
                step = plan.steps[index]
                failed_dependencies = [
                    next(item for item in plan.steps if item.id == dependency)
                    for dependency in step.depends_on
                    if next(
                        item for item in plan.steps if item.id == dependency
                    ).status != StepStatus.SUCCEEDED
                ]
                if failed_dependencies:
                    step.status = StepStatus.BLOCKED
                    if (
                        self.service.fail_closed_graph_evidence
                        and step.resource in graph_availability
                    ):
                        graph_availability[step.resource] = "not_checked"
                        index += 1
                        continue
                    raise RuntimeError(
                        f"Investigation step '{step.id}' is blocked by a failed dependency."
                    )
                self._audit("step_execution", correlation_id, task_id=step.id, status="started",
                            resource_name=step.resource)
                try:
                    self._execute_step(step, context)
                except RuntimeError as exc:
                    if (
                        not self.service.fail_closed_graph_evidence
                        or step.resource not in graph_availability
                        or "Node not found" in str(exc)
                    ):
                        raise
                    graph_availability[step.resource] = "unavailable"
                    index += 1
                    continue
                outputs[step.id] = step.output
                if step.resource in graph_availability:
                    graph_availability[step.resource] = "available"
                self._audit("step_execution", correlation_id, task_id=step.id, status="completed",
                            resource_name=step.resource)
                if step.id == "fraud_context" and self._has_suspicious_relationship(step.output):
                    if replans >= plan.max_replans:
                        raise RuntimeError("Investigation replan limit exhausted.")
                    replans += 1
                    related = InvestigationStep(
                        "related_entities",
                        "retrieve",
                        "fraud_graph",
                        {"query": f"Inspect related entities for {customer_id}", "source": "fraud_graph",
                         "operation": "get_neighbors", "params": {"node_id": customer_id, "direction": "both"}},
                        "related entities",
                        ["fraud_context"],
                        self.max_retries_per_step,
                    )
                    if len(plan.steps) >= plan.max_steps:
                        raise RuntimeError("Investigation step limit exhausted during replanning.")
                    plan.steps.insert(index + 1, related)
                    plan.validate()
                    metrics.increment("replans")
                    self._audit("replan", correlation_id, status="created",
                                metadata={"replan_count": replans, "reason": "suspicious_relationship"})
                    log_event(
                        "investigation.replan",
                        request_id=correlation_id,
                        actor=actor,
                        status="created",
                        replan_count=replans,
                        reason="suspicious_relationship",
                    )
                index += 1
            evidence = EvidenceSet()
            for step in plan.steps:
                for item in step.evidence.items:
                    evidence.add(item)
            customer_node_output = outputs.get("resolve_subject", {})
            customer_node = customer_node_output.get("result")
            if self.service.fail_closed_graph_evidence and any(
                status != "available" for status in graph_availability.values()
            ):
                result = self.service.build_partial_result(
                    customer_id,
                    graph_availability=graph_availability,
                    transaction_rows=self._results(outputs.get("transactions")),
                    alert_rows=self._results(outputs.get("alerts")),
                    investigation_rows=self._results(outputs.get("investigations")),
                    evidence=evidence,
                    resources_consulted=[
                        step.resource for step in plan.steps
                        if step.status == StepStatus.SUCCEEDED and step.resource
                    ],
                    customer_node=customer_node,
                )
                metrics.increment("failed_investigations")
                self._audit(
                    "investigation_partial",
                    correlation_id,
                    status="partial",
                    duration_ms=duration_ms(start),
                    metadata={
                        "failed_resources": result.unavailable_resources,
                        "replan_count": replans,
                        "sqlite_availability": result.evidence_availability["sqlite"],
                    },
                )
                return result

            result = self.service.build_result(
                customer_node=customer_node,
                fraud_neighbors=self._results(outputs.get("fraud_context")),
                transaction_rows=self._results(outputs.get("transactions")),
                alert_rows=self._results(outputs.get("alerts")),
                investigation_rows=self._results(outputs.get("investigations")),
                evidence=evidence,
                resources_consulted=[
                    step.resource for step in plan.steps
                    if step.status == StepStatus.SUCCEEDED and step.resource
                ],
            )
            metrics.increment("successful_investigations")
            self._audit("investigation_completed", correlation_id, status="completed",
                        duration_ms=duration_ms(start),
                        metadata={"risk_assessment": result.risk_assessment,
                                  "replan_count": replans})
            return result
        except Exception as exc:
            metrics.increment("failed_investigations")
            self._audit("investigation_failed", correlation_id, status="failed",
                        duration_ms=duration_ms(start),
                        metadata={"error_class": classify_error(exc), "replans": replans})
            raise


__all__ = [
    "FraudComparisonResult",
    "FraudInvestigationWorkflow",
    "FraudQueryResult",
    "InvestigationPlan",
    "InvestigationStep",
    "StepStatus",
]
