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

        signal_labels = {
            "open_high_severity_alerts": "Open high-severity alerts",
            "elevated_transaction_activity": "Elevated transaction activity",
            "shared_device_relationship": "Shared-device relationship",
            "active_investigation": "An associated investigation record",
        }
        signal_descriptions = [
            signal_labels.get(signal, signal.replace("_", " ").capitalize())
            for signal in self.contributing_signals
        ]
        if complete_assessment and signal_descriptions:
            risk_explanation += (
                " Recorded contributing signals: "
                + ", ".join(signal_descriptions)
                + "."
            )
        elif complete_assessment:
            risk_explanation += " No contributing signals were recorded."

        key_observations = []
        signal_evidence_steps = {
            "open_high_severity_alerts": {"alerts"},
            "elevated_transaction_activity": {"transactions"},
            "shared_device_relationship": {"fraud_context", "related_entities"},
            "active_investigation": {"investigations"},
        }
        for index, finding in enumerate(self.findings):
            signal = (
                self.contributing_signals[index]
                if index < len(self.contributing_signals)
                else None
            )
            matching_steps = signal_evidence_steps.get(signal, set())
            evidence_sources = list(dict.fromkeys(
                item.source
                for item in self.supporting_evidence.items
                if item.metadata.get("step_id") in matching_steps
            ))
            observation = {
                "text": finding,
                "classification": "observed",
            }
            if evidence_sources:
                observation["evidence_sources"] = evidence_sources
            if signal == "shared_device_relationship":
                observation["interpretation"] = (
                    "A shared-device relationship is an investigative lead, "
                    "not proof of fraud."
                )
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
        return " ".join(output.split()) if one_line else output


@dataclass
class FraudComparisonResult:
    results: list[InvestigationResult]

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
