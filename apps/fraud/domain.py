"""Fraud investigation domain entities and result contracts."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from core.contracts.evidence import EvidenceSet


def _required(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")
    return value.strip()


@dataclass(frozen=True)
class Customer:
    customer_id: str
    name: str | None = None
    risk_level: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "customer_id", _required(self.customer_id, "customer_id"))


@dataclass(frozen=True)
class Account:
    account_id: str
    customer_id: str
    status: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "account_id", _required(self.account_id, "account_id"))
        object.__setattr__(self, "customer_id", _required(self.customer_id, "customer_id"))


@dataclass(frozen=True)
class Transaction:
    transaction_id: str
    customer_id: str
    amount: float
    status: str
    account_id: str | None = None
    merchant_id: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "transaction_id", _required(self.transaction_id, "transaction_id"))
        object.__setattr__(self, "customer_id", _required(self.customer_id, "customer_id"))
        if self.amount < 0:
            raise ValueError("amount must not be negative.")


@dataclass(frozen=True)
class Merchant:
    merchant_id: str
    name: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "merchant_id", _required(self.merchant_id, "merchant_id"))


@dataclass(frozen=True)
class Device:
    device_id: str

    def __post_init__(self):
        object.__setattr__(self, "device_id", _required(self.device_id, "device_id"))


@dataclass(frozen=True)
class Address:
    address_id: str

    def __post_init__(self):
        object.__setattr__(self, "address_id", _required(self.address_id, "address_id"))


@dataclass(frozen=True)
class FraudAlert:
    alert_id: str
    customer_id: str
    alert_type: str
    severity: str
    status: str

    def __post_init__(self):
        object.__setattr__(self, "alert_id", _required(self.alert_id, "alert_id"))
        object.__setattr__(self, "customer_id", _required(self.customer_id, "customer_id"))


@dataclass(frozen=True)
class FraudCase:
    fraud_case_id: str
    customer_id: str
    status: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "fraud_case_id", _required(self.fraud_case_id, "fraud_case_id"))
        object.__setattr__(self, "customer_id", _required(self.customer_id, "customer_id"))


@dataclass(frozen=True)
class Investigation:
    investigation_id: str
    customer_id: str
    fraud_case_id: str
    status: str

    def __post_init__(self):
        object.__setattr__(self, "investigation_id", _required(self.investigation_id, "investigation_id"))
        object.__setattr__(self, "customer_id", _required(self.customer_id, "customer_id"))


@dataclass(frozen=True)
class InvestigationEvent:
    event_type: str
    payload: Any
    investigation_id: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "event_type", _required(self.event_type, "event_type"))


@dataclass
class InvestigationResult:
    subject: Customer
    findings: list[str] = field(default_factory=list)
    risk_assessment: str | None = "low"
    supporting_evidence: EvidenceSet = field(default_factory=EvidenceSet)
    contributing_signals: list[str] = field(default_factory=list)
    resources_consulted: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    status: str = "complete"
    evidence_availability: dict[str, Any] = field(
        default_factory=lambda: {
            "sqlite": "available",
            "neo4j": {
                "customer_graph": "available",
                "fraud_graph": "available",
            },
        }
    )
    unavailable_resources: list[str] = field(default_factory=list)
    finding_details: dict[str, dict[str, Any]] = field(default_factory=dict)
    requires_synthesis: bool = False

    def __post_init__(self):
        if self.status not in {"complete", "partial"}:
            raise ValueError("status must be complete or partial.")
        if self.status == "complete" and self.risk_assessment not in {
            "low",
            "medium",
            "high",
        }:
            raise ValueError("Complete investigations require a deterministic risk assessment.")
        if self.status == "partial" and self.risk_assessment is not None:
            raise ValueError("Partial investigations must not include a risk assessment.")

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": {
                "customer_id": self.subject.customer_id,
                "name": self.subject.name,
                "risk_level": self.subject.risk_level,
            },
            "findings": list(self.findings),
            "risk_assessment": self.risk_assessment,
            "status": self.status,
            "evidence_availability": dict(self.evidence_availability),
            "unavailable_resources": list(self.unavailable_resources),
            "narrative": self.to_narrative(),
            "contributing_signals": list(self.contributing_signals),
            "resources_consulted": list(self.resources_consulted),
            "metadata": dict(self.metadata),
            "evidence": [
                {
                    "source": item.source,
                    "content": item.content,
                    "evidence_type": item.evidence_type,
                    "metadata": dict(item.metadata),
                }
                for item in self.supporting_evidence.items
            ],
        }

    def to_narrative(self) -> dict[str, Any]:
        """Build a concise report narrative solely from recorded result fields."""
        complete_assessment = (
            self.status == "complete" and self.risk_assessment is not None
        )
        if complete_assessment:
            headline = (
                f"{self.subject.customer_id} investigation completed - "
                f"{self.risk_assessment.upper()} risk"
            )
            risk_explanation = (
                f"The deterministic investigation workflow classified this case "
                f"as {self.risk_assessment.upper()}."
            )
        else:
            headline = f"{self.subject.customer_id} investigation is partial"
            risk_explanation = (
                "No deterministic risk classification is available because "
                "required evidence is incomplete."
            )


        signal_count = len(self.contributing_signals)
        open_high_alert = "open_high_severity_alerts" in self.contributing_signals
        if complete_assessment and self.risk_assessment == "high":
            high_reasons = []
            if signal_count >= 2:
                high_reasons.append(
                    f"two or more contributing signals ({signal_count} recorded)"
                )
            if open_high_alert:
                high_reasons.append("at least one open high-severity alert")
            if high_reasons:
                risk_explanation = (
                    "The deterministic rule assigns HIGH risk when there are two or more contributing "
                    "signals or at least one open high-severity alert. This result "
                    "met the rule through these recorded trigger(s): "
                    + "; ".join(high_reasons)
                    + "."
                )
            else:
                risk_explanation = (
                    "The workflow recorded HIGH risk, but the available signal "
                    "details do not identify which HIGH-risk rule was met."
                )
        elif complete_assessment and self.risk_assessment == "medium":
            if signal_count >= 1 and not open_high_alert:
                risk_explanation = (
                    "The deterministic rule assigns MEDIUM risk when at least one contributing signal "
                    "is present and neither HIGH-risk condition applies. This result "
                    f"recorded {signal_count} contributing signal(s) and no "
                    "open-high-severity-alert signal."
                )
            else:
                risk_explanation = (
                    "The workflow recorded MEDIUM risk, but the available signal "
                    "details do not explain why the HIGH-risk conditions did not apply."
                )
        elif complete_assessment and self.risk_assessment == "low":
            if signal_count == 0:
                risk_explanation = (
                    "The deterministic rule assigns LOW risk when no contributing signals are present. "
                    "This result recorded no contributing signals."
                )
            else:
                risk_explanation = (
                    "The workflow recorded LOW risk, but also recorded contributing "
                    "signals; the available result does not explain this mismatch."
                )

        key_observations = []
        for finding in self.findings:
            details = self.finding_details.get(finding, {})
            matching_steps = set(details.get("supporting_steps", []))
            evidence_sources = list(dict.fromkeys(
                item.source
                for item in self.supporting_evidence.items
                if item.metadata.get("step_id") in matching_steps
            ))
            observation = {
                "text": finding,
                "classification": details.get("classification", "unclassified"),
            }
            if evidence_sources:
                observation["evidence_sources"] = evidence_sources
            if details.get("interpretation"):
                observation["interpretation"] = details["interpretation"]
            key_observations.append(observation)

        limitations = []
        sqlite_status = self.evidence_availability.get("sqlite", "unknown")
        if sqlite_status != "available":
            limitations.append(f"SQLite evidence is {sqlite_status}.")
        neo4j_status = self.evidence_availability.get("neo4j", {})
        if isinstance(neo4j_status, dict):
            for resource, status in sorted(neo4j_status.items()):
                if status in {"unavailable", "partial", "not_checked", "unknown"}:
                    limitations.append(f"{resource} evidence is {status}.")
        if self.status == "partial" and not limitations:
            limitations.append(
                "The workflow marked this investigation partial; the reason "
                "was not included in the availability details."
            )
        if not limitations:
            limitations.append("No additional limitations were recorded by the workflow.")

        recommended_follow_up = []
        unavailable = list(dict.fromkeys(
            self.unavailable_resources
            + [
                resource
                for resource, status in neo4j_status.items()
                if isinstance(neo4j_status, dict)
                and status in {"unavailable", "not_checked"}
            ]
        )) if isinstance(neo4j_status, dict) else list(self.unavailable_resources)
        if sqlite_status != "available":
            unavailable.append("SQLite")
        if unavailable:
            recommended_follow_up.append(
                "Restore or verify the unavailable evidence source(s) and rerun "
                "the investigation before relying on a final assessment: "
                + ", ".join(dict.fromkeys(unavailable))
                + "."
            )
        elif self.findings:
            recommended_follow_up.append(
                "Review the supporting source records and associated findings "
                "before taking action."
            )
        else:
            recommended_follow_up.append(
                "No follow-up action was proposed by the deterministic workflow."
            )

        overview = (
            f"Investigation status: {self.status}. "
            + (
                f"Deterministic risk classification: {self.risk_assessment.upper()}."
                if complete_assessment
                else "Deterministic risk classification: unavailable."
            )
        )
        rationale = [
            f"The investigation request was scoped to customer {self.subject.customer_id}."
        ]
        rationale.extend(
            f"Workflow-recorded finding: {finding}"
            for finding in self.findings
        )
        if not self.findings:
            rationale.append("The workflow returned no findings.")
        if "shared_device_relationship" in self.contributing_signals:
            rationale.append(
                "A shared device indicates a relationship to review; it does "
                "not establish that either customer committed fraud."
            )
        if not complete_assessment:
            rationale.append(
                "The workflow did not produce a final classification because "
                "required evidence was incomplete."
            )

        return {
            "headline": headline,
            "overview": overview,
            "risk_explanation": risk_explanation,
            "key_observations": key_observations,
            "rationale": rationale,
            "recommended_follow_up": recommended_follow_up,
            "limitations": limitations,
            "deterministic_assessment": complete_assessment,
        }

    def to_user_text(self, *, one_line: bool = False) -> str:
        """Render authoritative investigation facts without model synthesis."""
        title = f"{self.subject.customer_id} Investigation"
        if self.status == "partial":
            risk = "Risk: UNAVAILABLE (required graph evidence is incomplete)"
        else:
            risk = f"Risk: {self.risk_assessment.upper()}"
        findings = list(self.findings)
        resources = ", ".join(self.resources_consulted) or "none"
        availability = self._availability_text()
        if one_line:
            finding_text = "; ".join(
                finding.rstrip(".") for finding in findings
            ) if findings else "No findings"
            if self.status == "complete":
                return (
                    f"{title}: {self.risk_assessment.upper()}; "
                    f"{finding_text}. Resources: {resources}"
                )
            return (
                f"{title}: {self.status.upper()}; "
                f"{risk.removeprefix('Risk: ')}; {finding_text}. "
                f"Evidence: {availability}. Resources: {resources}"
            )
        finding_lines = "\n".join(f"- {finding}" for finding in findings) or "- No findings"
        if self.status == "complete":
            return (
                f"{title}\n\nRisk: {self.risk_assessment.upper()}\n\n"
                f"Findings:\n{finding_lines}\n\nResources consulted:\n{resources}"
            )
        return (
            f"{title}\n\nStatus: {self.status.upper()}\n{risk}\n\n"
            f"Findings:\n{finding_lines}\n\n"
            f"Evidence availability:\n{availability}\n\n"
            f"Resources consulted:\n{resources}"
        )

    def _availability_text(self) -> str:
        neo4j = self.evidence_availability.get("neo4j", {})
        neo4j_text = ", ".join(
            f"{resource}={status}"
            for resource, status in sorted(neo4j.items())
        ) if isinstance(neo4j, dict) else str(neo4j)
        return (
            f"SQLite={self.evidence_availability.get('sqlite', 'unknown')}; "
            f"Neo4j ({neo4j_text})"
        )

    def to_query_text(self, query: str) -> str:
        """Present query-specific deterministic caveats with the authoritative result."""
        if self.status == "partial":
            return (
                "No final risk classification is available because required "
                "Neo4j graph evidence is incomplete.\n\n"
                f"{self.to_user_text()}"
            )
        if "score" not in query.lower() and "probability" not in query.lower():
            return self.to_user_text()
        return (
            "A numeric fraud score or probability is not available. "
            f"The deterministic categorical assessment for "
            f"{self.subject.customer_id} is {self.risk_assessment.upper()}.\n\n"
            f"{self.to_user_text()}"
        )

    def to_follow_up_text(
        self,
        *,
        kind: str,
        previous_response: str = "",
    ) -> str:
        """Render a deterministic continuation from this investigation result."""
        if kind == "summarize":
            return self.to_user_text(one_line=True)

        details = []
        count_labels = (
            ("transaction_count", "Transaction records reviewed"),
            ("alert_count", "Alert records reviewed"),
            ("investigation_count", "Investigation records reviewed"),
        )
        for key, label in count_labels:
            if key in self.metadata:
                details.append(f"- {label}: {self.metadata[key]}")

        signal_labels = {
            "open_high_severity_alerts": "Open high-severity alerts",
            "elevated_transaction_activity": "Elevated transaction activity",
            "shared_device_relationship": "Shared-device relationship",
            "active_investigation": "Active investigation record",
        }
        signals = [
            signal_labels.get(signal, signal.replace("_", " ").capitalize())
            for signal in self.contributing_signals
        ]
        if signals:
            details.append(f"- Contributing signals: {', '.join(signals)}")

        base = self.to_user_text()
        if not details:
            return base
        return f"{base}\n\nAdditional detail:\n" + "\n".join(details)


@dataclass
class FraudQueryResult:
    subject_ids: list[str]
    query_label: str
    records: list[dict[str, Any]]
    resources_consulted: list[str]
    calculation: dict[str, Any] | None = None
    unsupported_entities: list[str] = field(default_factory=list)
    analysis_depth: str = "simple"

    def __post_init__(self):
        if self.analysis_depth not in {"simple", "intermediate", "complex"}:
            raise ValueError("analysis_depth must be simple, intermediate, or complex.")

    @property
    def requires_synthesis(self) -> bool:
        return True

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject_ids": list(self.subject_ids),
            "query_label": self.query_label,
            "records": list(self.records),
            "resources_consulted": list(self.resources_consulted),
            "calculation": dict(self.calculation) if self.calculation else None,
            "unsupported_entities": list(self.unsupported_entities),
            "analysis_depth": self.analysis_depth,
        }

    def to_user_text(self, *, one_line: bool = False) -> str:
        subjects = ", ".join(self.subject_ids)
        if self.records:
            records = "\n".join(
                f"- {json.dumps(record, sort_keys=True, default=str)}"
                for record in self.records
            )
        else:
            records = "- No matching records."
        output = (
            f"{self.query_label.title()} for {subjects}\n\n"
            f"Results:\n{records}\n\n"
            f"Resources consulted:\n{', '.join(self.resources_consulted)}"
        )
        if self.calculation is not None:
            output += (
                "\n\nDeterministic calculation:\n"
                f"{self.calculation['name']}: {self.calculation['value']}"
            )
        if self.unsupported_entities:
            output += (
                "\n\nUnsupported identifiers not investigated: "
                + ", ".join(self.unsupported_entities)
            )
        return " ".join(output.split()) if one_line else output


@dataclass
class FraudQueryAggregateResult:
    requested_entities: list[str]
    results: list[FraudQueryResult]
    unresolved_entities: list[str] = field(default_factory=list)
    unsupported_entities: list[str] = field(default_factory=list)
    source_failures: dict[str, str] = field(default_factory=dict)
    analysis_depth: str = "intermediate"

    def __post_init__(self):
        if self.analysis_depth not in {"simple", "intermediate", "complex"}:
            raise ValueError("analysis_depth must be simple, intermediate, or complex.")

    @property
    def requires_synthesis(self) -> bool:
        return True

    @property
    def outcome(self) -> str:
        return (
            "partial"
            if self.unresolved_entities or self.unsupported_entities or self.source_failures
            else "complete"
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "requested_entities": list(self.requested_entities),
            "resolved_entities": [
                customer_id
                for result in self.results
                for customer_id in result.subject_ids
            ],
            "unresolved_entities": list(self.unresolved_entities),
            "unsupported_entities": list(self.unsupported_entities),
            "source_failures": dict(self.source_failures),
            "analysis_depth": self.analysis_depth,
            "results": [result.as_dict() for result in self.results],
        }

    def to_user_text(self, *, one_line: bool = False) -> str:
        lines = [
            f"Targeted query outcome: {self.outcome.upper()}",
            f"Requested customers: {', '.join(self.requested_entities)}",
        ]
        for result in self.results:
            lines.append(result.to_user_text())
        if self.unresolved_entities:
            lines.append(
                "Unresolved customers: " + ", ".join(self.unresolved_entities)
            )
        if self.unsupported_entities:
            lines.append(
                "Unsupported identifiers not investigated: "
                + ", ".join(self.unsupported_entities)
            )
        if self.source_failures:
            lines.append(
                "Unavailable sources: "
                + ", ".join(
                    f"{source} ({failure})"
                    for source, failure in sorted(self.source_failures.items())
                )
            )
        if self.outcome == "partial":
            lines.append(
                "Results are partial; no conclusion should be drawn from evidence "
                "that could not be retrieved."
            )
        text = "\n\n".join(lines)
        return " ".join(text.split()) if one_line else text


@dataclass
class FraudAggregateInvestigationResult:
    requested_entities: list[str]
    resolved_entities: list[str]
    unresolved_entities: list[str]
    results: list[InvestigationResult]
    unsupported_entities: list[str] = field(default_factory=list)

    @property
    def outcome(self) -> str:
        if self.unresolved_entities or self.unsupported_entities:
            return "partial"
        if any(result.status == "partial" for result in self.results):
            return "partial"
        return "complete"

    def to_user_text(self, *, one_line: bool = False) -> str:
        requested = ", ".join(self.requested_entities)
        resolved = ", ".join(self.resolved_entities) or "none"
        unresolved = ", ".join(self.unresolved_entities) or "none"
        lines = [
            f"Aggregated investigation outcome: {self.outcome.upper()}",
            f"Requested entities: {requested}",
            f"Resolved entities: {resolved}",
            f"Unresolved entities: {unresolved}",
        ]
        for result in self.results:
            risk = result.risk_assessment.upper() if result.risk_assessment else "UNAVAILABLE"
            lines.append(
                f"{result.subject.customer_id}: {result.status.upper()}, "
                f"risk={risk}; findings={len(result.findings)}"
            )
        if self.unsupported_entities:
            lines.append(
                "Not treated as customer IDs: "
                + ", ".join(self.unsupported_entities)
            )
        text = "\n".join(lines)
        return " ".join(text.split()) if one_line else text

    def to_narrative(self) -> dict[str, Any]:
        """Summarize only recorded per-entity results and identifiers."""
        risk_counts = {
            risk: sum(result.risk_assessment == risk for result in self.results)
            for risk in ("high", "medium", "low")
        }
        observations = []
        rationale = []
        for result in self.results:
            customer_id = result.subject.customer_id
            risk = result.risk_assessment.upper() if result.risk_assessment else "UNAVAILABLE"
            for finding in result.findings:
                details = result.finding_details.get(finding, {})
                observations.append({
                    "entity_id": customer_id,
                    "text": finding,
                    "classification": details.get("classification", "unclassified"),
                })
            rationale.append(
                f"{customer_id}: {result.status}; deterministic risk "
                f"{risk}; {len(result.findings)} recorded finding(s)."
            )
        if self.unresolved_entities:
            rationale.extend(
                f"{customer_id}: no authoritative customer record was resolved."
                for customer_id in self.unresolved_entities
            )
        limitations = []
        if self.unresolved_entities:
            limitations.append(
                "One or more requested customer IDs could not be resolved."
            )
        if any(result.status == "partial" for result in self.results):
            limitations.append(
                "At least one entity has incomplete evidence and no final risk classification."
            )
        if self.unsupported_entities:
            limitations.append(
                "Identifier(s) not matching the supported customer-ID format were not investigated as customers: "
                + ", ".join(self.unsupported_entities)
                + "."
            )
        if not limitations:
            limitations.append("No additional limitations were recorded.")

        outcome = self.outcome
        return {
            "headline": f"Multi-customer investigation {outcome}",
            "overview": (
                f"Requested {len(self.requested_entities)} customer(s); "
                f"{len(self.resolved_entities)} resolved and "
                f"{len(self.unresolved_entities)} unresolved. "
                f"Recorded deterministic risk counts: {risk_counts['high']} high, "
                f"{risk_counts['medium']} medium, {risk_counts['low']} low."
            ),
            "risk_explanation": (
                "Each risk classification was produced by the deterministic "
                "investigation rules; the model does not assign or change risk."
            ),
            "key_observations": observations,
            "rationale": rationale,
            "recommended_follow_up": [
                "Review each entity's attributed operational and graph evidence separately."
            ],
            "limitations": limitations,
            "deterministic_assessment": (
                outcome == "complete"
                and all(result.risk_assessment is not None for result in self.results)
            ),
        }


@dataclass
class FraudComparisonResult:
    results: list[InvestigationResult]
    requested_entities: list[str] = field(default_factory=list)
    unresolved_entities: list[str] = field(default_factory=list)

    @property
    def requires_synthesis(self) -> bool:
        return True

    @property
    def outcome(self) -> str:
        return (
            "partial"
            if self.unresolved_entities
            or any(result.status == "partial" for result in self.results)
            else "complete"
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "requested_entities": list(self.requested_entities),
            "resolved_entities": [
                result.subject.customer_id for result in self.results
            ],
            "unresolved_entities": list(self.unresolved_entities),
            "results": [result.as_dict() for result in self.results],
        }

    def to_user_text(self, *, one_line: bool = False) -> str:
        lines = [
            f"{result.subject.customer_id}: "
            f"{result.risk_assessment.upper() if result.risk_assessment else 'UNAVAILABLE'} risk "
            f"({len(result.findings)} deterministic finding(s))"
            for result in self.results
        ]
        output = "Customer comparison\n\n" + "\n".join(f"- {line}" for line in lines)
        resources = list(dict.fromkeys(
            resource
            for result in self.results
            for resource in result.resources_consulted
        ))
        output += f"\n\nResources consulted:\n{', '.join(resources)}"
        return " ".join(output.split()) if one_line else output
