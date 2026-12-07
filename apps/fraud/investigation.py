"""Deterministic fraud investigation service."""

from __future__ import annotations

from typing import Any

from core.contracts.evidence import Evidence, EvidenceSet

from apps.fraud.domain import (
    Customer,
    FraudAlert,
    Investigation,
    InvestigationResult,
    Transaction,
)
from apps.fraud.identity import DEFAULT_ACTOR


class FraudInvestigationService:
    """Gather and correlate fraud facts through injected generic resources."""

    def __init__(
        self,
        graph_registry,
        source_registry,
        policy,
        *,
        fail_closed_graph_evidence: bool = False,
    ):
        self.graph_registry = graph_registry
        self.source_registry = source_registry
        self.policy = policy
        self.fail_closed_graph_evidence = fail_closed_graph_evidence

    def _authorize(self, actor: str, resource_type: str, resource_name: str) -> None:
        decision = self.policy.authorize_resource(actor, resource_type, resource_name, "read")
        if not decision.allowed:
            raise PermissionError(f"Unauthorized access to {resource_type}: {resource_name}")

    @staticmethod
    def _customer_name(
        customer_node: dict[str, Any] | None,
        transaction_rows: list[dict[str, Any]],
    ) -> str | None:
        properties = (customer_node or {}).get("properties", {})
        candidates = [
            properties.get("name"),
            properties.get("full_name"),
            *(
                row.get("customer_name") or row.get("full_name")
                for row in transaction_rows
            ),
        ]
        return next(
            (
                candidate.strip()
                for candidate in candidates
                if isinstance(candidate, str) and candidate.strip()
            ),
            None,
        )

    @staticmethod
    def _add_graph_evidence(
        evidence: EvidenceSet,
        source: str,
        value: Any,
        kind: str,
        *,
        step_id: str | None = None,
    ) -> None:
        metadata = {"step_id": step_id} if step_id else {}
        evidence.add(Evidence(source, str(value), kind, metadata))

    def build_result(
        self,
        customer_node: dict[str, Any],
        fraud_neighbors: list[dict[str, Any]],
        transaction_rows: list[dict[str, Any]],
        alert_rows: list[dict[str, Any]],
        investigation_rows: list[dict[str, Any]],
        evidence: EvidenceSet | None = None,
        resources_consulted: list[str] | None = None,
    ) -> InvestigationResult:
        """Correlate already-authorized observations without performing I/O."""
        properties = customer_node.get("properties", {})
        customer_id = customer_node.get("id")
        if not isinstance(customer_id, str) or not customer_id.strip():
            raise ValueError("customer_node must contain a non-empty id.")
        subject = Customer(
            customer_id,
            self._customer_name(customer_node, transaction_rows),
            properties.get("risk", properties.get("risk_level")),
        )
        evidence = evidence or EvidenceSet()
        transactions = [
            Transaction(
                transaction_id=row["transaction_id"],
                customer_id=row["customer_id"],
                amount=float(row["amount"]),
                status=row["status"],
                account_id=row.get("account_id"),
                merchant_id=row.get("merchant_id"),
            )
            for row in transaction_rows
        ]
        alerts = [
            FraudAlert(
                alert_id=row["alert_id"],
                customer_id=row["customer_id"],
                alert_type=row["alert_type"],
                severity=row["severity"],
                status=row["status"],
            )
            for row in alert_rows
        ]
        investigations = [
            Investigation(
                investigation_id=row["investigation_id"],
                customer_id=row["customer_id"],
                fraud_case_id=row["fraud_case_id"],
                status=row["status"],
            )
            for row in investigation_rows
        ]
        findings: list[str] = []
        signals: list[str] = []
        finding_details: dict[str, dict[str, Any]] = {}

        def add_finding(
            text: str,
            signal: str,
            supporting_steps: list[str],
            *,
            classification: str = "recorded_observation",
            interpretation: str | None = None,
        ) -> None:
            signals.append(signal)
            findings.append(text)
            details: dict[str, Any] = {
                "classification": classification,
                "supporting_steps": supporting_steps,
            }
            if interpretation:
                details["interpretation"] = interpretation
            finding_details[text] = details

        high_alerts = [alert for alert in alerts if alert.severity == "high" and alert.status == "open"]
        if high_alerts:
            add_finding(
                f"{len(high_alerts)} open high-severity fraud alert(s) are associated with the customer.",
                "open_high_severity_alerts",
                ["alerts"],
            )
        if len(transactions) >= 2 and sum(transaction.amount for transaction in transactions) > 2000:
            add_finding(
                "Transaction activity exceeds the deterministic investigation threshold.",
                "elevated_transaction_activity",
                ["transactions"],
                classification="deterministic_signal",
            )
        shared_device = any(
            str(item.get("relationship", {}).get("type", "")).upper()
            in {"SHARES_DEVICE_WITH", "SHARED_DEVICE", "LINKED_TO"}
            for item in fraud_neighbors
            if item.get("relationship")
        )
        if shared_device:
            add_finding(
                "The customer is connected to another customer through a shared device.",
                "shared_device_relationship",
                ["fraud_context", "related_entities"],
                interpretation=(
                    "A shared-device relationship is an investigative lead, "
                    "not proof of fraud."
                ),
            )
        if investigations:
            add_finding(
                "An investigation record is associated with the customer.",
                "active_investigation",
                ["investigations"],
            )
        risk = "high" if len(signals) >= 2 or high_alerts else "medium" if signals else "low"
        return InvestigationResult(
            subject=subject,
            findings=findings,
            risk_assessment=risk,
            supporting_evidence=evidence,
            contributing_signals=signals,
            finding_details=finding_details,
            resources_consulted=list(dict.fromkeys(resources_consulted or [])),
            metadata={
                "transaction_count": len(transactions),
                "alert_count": len(alerts),
                "investigation_count": len(investigations),
            },
        )

    def build_partial_result(
        self,
        customer_id: str,
        *,
        graph_availability: dict[str, str],
        transaction_rows: list[dict[str, Any]],
        alert_rows: list[dict[str, Any]],
        investigation_rows: list[dict[str, Any]],
        evidence: EvidenceSet,
        resources_consulted: list[str],
        customer_node: dict[str, Any] | None = None,
    ) -> InvestigationResult:
        """Return SQLite evidence without scoring when required graph evidence is missing."""
        properties = (customer_node or {}).get("properties", {})
        unavailable_resources = [
            resource
            for resource, status in graph_availability.items()
            if status == "unavailable"
        ]
        not_checked_resources = [
            resource
            for resource, status in graph_availability.items()
            if status == "not_checked"
        ]
        return InvestigationResult(
            subject=Customer(
                customer_id,
                self._customer_name(customer_node, transaction_rows),
                properties.get("risk", properties.get("risk_level")),
            ),
            findings=[
                "Investigation is incomplete because required Neo4j graph evidence is unavailable."
            ],
            finding_details={
                "Investigation is incomplete because required Neo4j graph evidence is unavailable.": {
                    "classification": "source_availability",
                    "supporting_steps": [],
                }
            },
            risk_assessment=None,
            supporting_evidence=evidence,
            resources_consulted=list(dict.fromkeys(resources_consulted)),
            metadata={
                "transaction_count": len(transaction_rows),
                "alert_count": len(alert_rows),
                "investigation_count": len(investigation_rows),
                "failed_resources": unavailable_resources,
                "not_checked_resources": not_checked_resources,
            },
            status="partial",
            evidence_availability={
                "sqlite": "available",
                "neo4j": dict(graph_availability),
            },
            unavailable_resources=unavailable_resources,
        )

    def _investigate_fail_closed(
        self,
        customer_id: str,
        evidence: EvidenceSet,
    ) -> InvestigationResult:
        business_db = self.source_registry.get("business_db")
        query_rows = (
            (
                "transactions",
                "SELECT t.transaction_id, t.account_id, t.customer_id, t.merchant_id, "
                "m.merchant_name AS merchant_name, c.full_name AS customer_name, "
                "t.amount, t.currency, t.occurred_at, t.status "
                "FROM transactions AS t "
                "LEFT JOIN merchants AS m ON m.merchant_id = t.merchant_id "
                "LEFT JOIN customers AS c ON c.customer_id = t.customer_id "
                "WHERE t.customer_id = %s ORDER BY t.occurred_at",
            ),
            (
                "fraud_alerts",
                "SELECT alert_id, customer_id, transaction_id, alert_type, severity, status "
                "FROM fraud_alerts WHERE customer_id = %s ORDER BY created_at",
            ),
            (
                "investigations",
                "SELECT investigation_id, customer_id, fraud_case_id, status "
                "FROM investigations WHERE customer_id = %s ORDER BY opened_at",
            ),
        )
        sqlite_rows = {
            key: business_db.retrieve(query, parameters=(customer_id,))
            for key, query in query_rows
        }
        for step_id, rows in sqlite_rows.items():
            for row in rows:
                self._add_graph_evidence(
                    evidence, "business_db", row, "structured_data", step_id=step_id
                )

        graph_availability = {
            "customer_graph": "not_checked",
            "fraud_graph": "not_checked",
        }
        consulted = ["business_db"]
        customer_node = None
        try:
            customer_graph = self.graph_registry.get("customer_graph")
            customer_node = customer_graph.get_node(customer_id)
            graph_availability["customer_graph"] = "available"
            consulted.append("customer_graph")
            self._add_graph_evidence(
                evidence, "customer_graph", customer_node, "graph_node",
                step_id="resolve_subject",
            )
            customer_neighbors = customer_graph.get_neighbors(
                customer_id,
                direction="both",
            )
            for item in customer_neighbors:
                self._add_graph_evidence(
                    evidence, "customer_graph", item, "graph_relationship",
                    step_id="customer_context",
                )
        except KeyError as exc:
            if "Node not found" in str(exc):
                raise
            graph_availability["customer_graph"] = "unavailable"
            return self.build_partial_result(
                customer_id,
                graph_availability=graph_availability,
                transaction_rows=sqlite_rows["transactions"],
                alert_rows=sqlite_rows["fraud_alerts"],
                investigation_rows=sqlite_rows["investigations"],
                evidence=evidence,
                resources_consulted=consulted,
            )
        except Exception:
            graph_availability["customer_graph"] = "unavailable"
            return self.build_partial_result(
                customer_id,
                graph_availability=graph_availability,
                transaction_rows=sqlite_rows["transactions"],
                alert_rows=sqlite_rows["fraud_alerts"],
                investigation_rows=sqlite_rows["investigations"],
                evidence=evidence,
                resources_consulted=consulted,
            )

        try:
            fraud_graph = self.graph_registry.get("fraud_graph")
            fraud_neighbors = fraud_graph.get_neighbors(
                customer_id,
                direction="both",
            )
            graph_availability["fraud_graph"] = "available"
            consulted.append("fraud_graph")
            for item in fraud_neighbors:
                self._add_graph_evidence(
                    evidence, "fraud_graph", item, "graph_relationship",
                    step_id="fraud_context",
                )
        except Exception:
            graph_availability["fraud_graph"] = "unavailable"
            return self.build_partial_result(
                customer_id,
                graph_availability=graph_availability,
                transaction_rows=sqlite_rows["transactions"],
                alert_rows=sqlite_rows["fraud_alerts"],
                investigation_rows=sqlite_rows["investigations"],
                evidence=evidence,
                resources_consulted=consulted,
                customer_node=customer_node,
            )

        return self.build_result(
            customer_node=customer_node,
            fraud_neighbors=fraud_neighbors,
            transaction_rows=sqlite_rows["transactions"],
            alert_rows=sqlite_rows["fraud_alerts"],
            investigation_rows=sqlite_rows["investigations"],
            evidence=evidence,
            resources_consulted=consulted,
        )

    def get_risk_assessment(self, customer_id: str, actor: str = DEFAULT_ACTOR) -> InvestigationResult:
        """Return the existing deterministic risk assessment without a full report workflow."""
        if not isinstance(customer_id, str) or not customer_id.strip():
            raise ValueError("customer_id must be a non-empty string.")
        customer_id = customer_id.strip()
        evidence = EvidenceSet()
        consulted: list[str] = []

        for resource_type, resource_name in (
            ("knowledge_graph", "customer_graph"),
            ("knowledge_graph", "fraud_graph"),
            ("knowledge_source", "business_db"),
        ):
            self._authorize(actor, resource_type, resource_name)

        customer_graph = self.graph_registry.get("customer_graph")
        customer_node = customer_graph.get_node(customer_id)
        consulted.append("customer_graph")
        fraud_graph = self.graph_registry.get("fraud_graph")
        fraud_neighbors = fraud_graph.get_neighbors(customer_id, direction="both")
        consulted.append("fraud_graph")

        business_db = self.source_registry.get("business_db")
        transaction_rows = business_db.retrieve(
            "SELECT t.transaction_id, t.account_id, t.customer_id, t.merchant_id, "
            "m.merchant_name AS merchant_name, c.full_name AS customer_name, "
            "t.amount, t.currency, t.occurred_at, t.status "
            "FROM transactions AS t "
            "LEFT JOIN merchants AS m ON m.merchant_id = t.merchant_id "
            "LEFT JOIN customers AS c ON c.customer_id = t.customer_id "
            "WHERE t.customer_id = %s ORDER BY t.occurred_at",
            parameters=(customer_id,),
        )
        alert_rows = business_db.retrieve(
            "SELECT alert_id, customer_id, transaction_id, alert_type, severity, status "
            "FROM fraud_alerts WHERE customer_id = %s ORDER BY created_at",
            parameters=(customer_id,),
        )
        investigation_rows = business_db.retrieve(
            "SELECT investigation_id, customer_id, fraud_case_id, status "
            "FROM investigations WHERE customer_id = %s ORDER BY opened_at",
            parameters=(customer_id,),
        )
        consulted.append("business_db")

        return self.build_result(
            customer_node=customer_node,
            fraud_neighbors=fraud_neighbors,
            transaction_rows=transaction_rows,
            alert_rows=alert_rows,
            investigation_rows=investigation_rows,
            evidence=evidence,
            resources_consulted=consulted,
        )

    def investigate(self, customer_id: str, actor: str = DEFAULT_ACTOR) -> InvestigationResult:
        if not isinstance(customer_id, str) or not customer_id.strip():
            raise ValueError("customer_id must be a non-empty string.")
        customer_id = customer_id.strip()
        evidence = EvidenceSet()
        consulted: list[str] = []

        # Authorize every protected resource before performing any I/O.
        for resource_type, resource_name in (
            ("knowledge_graph", "customer_graph"),
            ("knowledge_graph", "fraud_graph"),
            ("knowledge_source", "business_db"),
        ):
            self._authorize(actor, resource_type, resource_name)

        if self.fail_closed_graph_evidence:
            return self._investigate_fail_closed(customer_id, evidence)

        customer_graph = self.graph_registry.get("customer_graph")
        customer_node = customer_graph.get_node(customer_id)
        consulted.append("customer_graph")
        self._add_graph_evidence(
            evidence, "customer_graph", customer_node, "graph_node",
            step_id="resolve_subject",
        )
        customer_neighbors = customer_graph.get_neighbors(customer_id, direction="both")
        for item in customer_neighbors:
            self._add_graph_evidence(
                evidence, "customer_graph", item, "graph_relationship",
                step_id="customer_context",
            )

        fraud_graph = self.graph_registry.get("fraud_graph")
        fraud_neighbors = fraud_graph.get_neighbors(customer_id, direction="both")
        consulted.append("fraud_graph")
        for item in fraud_neighbors:
            self._add_graph_evidence(
                evidence, "fraud_graph", item, "graph_relationship",
                step_id="fraud_context",
            )

        business_db = self.source_registry.get("business_db")
        transaction_rows = business_db.retrieve(
            "SELECT t.transaction_id, t.account_id, t.customer_id, t.merchant_id, "
            "m.merchant_name AS merchant_name, c.full_name AS customer_name, "
            "t.amount, t.currency, t.occurred_at, t.status "
            "FROM transactions AS t "
            "LEFT JOIN merchants AS m ON m.merchant_id = t.merchant_id "
            "LEFT JOIN customers AS c ON c.customer_id = t.customer_id "
            "WHERE t.customer_id = %s ORDER BY t.occurred_at",
            parameters=(customer_id,),
        )
        alert_rows = business_db.retrieve(
            "SELECT alert_id, customer_id, transaction_id, alert_type, severity, status "
            "FROM fraud_alerts WHERE customer_id = %s ORDER BY created_at",
            parameters=(customer_id,),
        )
        investigation_rows = business_db.retrieve(
            "SELECT investigation_id, customer_id, fraud_case_id, status "
            "FROM investigations WHERE customer_id = %s ORDER BY opened_at",
            parameters=(customer_id,),
        )
        consulted.append("business_db")
        for step_id, rows in (
            ("transactions", transaction_rows),
            ("alerts", alert_rows),
            ("investigations", investigation_rows),
        ):
            for row in rows:
                self._add_graph_evidence(
                    evidence, "business_db", row, "structured_data", step_id=step_id
                )

        return self.build_result(
            customer_node,
            fraud_neighbors,
            transaction_rows,
            alert_rows,
            investigation_rows,
            evidence=evidence,
            resources_consulted=consulted,
        )
