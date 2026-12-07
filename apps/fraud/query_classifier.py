"""Deterministic, role-aware classification for fraud-domain user queries.

Precedence is intentional: explicit customer-record retrieval wins over
policy wording; policy questions win over generic investigation terms;
investigation requests then precede general fraud analysis. Role scope is
applied after intent detection, so a classification can never grant access.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
import unicodedata

from apps.fraud.identifiers import extract_customer_ids, extract_unsupported_identifiers


class QueryCategory(str, Enum):
    CUSTOMER_INVESTIGATION = "CUSTOMER_INVESTIGATION"
    CUSTOMER_EVIDENCE = "CUSTOMER_EVIDENCE"
    FRAUD_ANALYSIS = "FRAUD_ANALYSIS"
    FRAUD_POLICY = "FRAUD_POLICY"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    UNSUPPORTED_QUERY = "UNSUPPORTED_QUERY"


class UserRole(str, Enum):
    ADMIN = "admin"
    SUPPORT = "support"
    UNKNOWN = "unknown"


class QueryAction(str, Enum):
    RUN_INVESTIGATION = "run_investigation"
    RETRIEVE_CUSTOMER_EVIDENCE = "retrieve_customer_evidence"
    RETRIEVE_RISK_ASSESSMENT = "retrieve_risk_assessment"
    RETRIEVE_TRANSACTION_HISTORY = "retrieve_transaction_history"
    ANALYZE_TRANSACTIONS = "analyze_transactions"
    RETRIEVE_CONNECTED_DEVICES = "retrieve_connected_devices"
    RETRIEVE_CONNECTED_ACCOUNTS = "retrieve_connected_accounts"
    RETRIEVE_ALERTS = "retrieve_alerts"
    ANALYZE_FRAUD = "analyze_fraud"
    RETRIEVE_POLICY = "retrieve_policy"
    CLARIFY = "clarify"
    REJECT = "reject"


@dataclass(frozen=True)
class ConversationContext:
    """A narrowly scoped customer reference from a recognized prior turn."""

    customer_id: str | None = None
    reliable: bool = False


@dataclass(frozen=True)
class QueryClassification:
    category: QueryCategory
    intent: str
    role: UserRole
    customer_id: str | None
    action: QueryAction
    missing_information: tuple[str, ...]
    reason: str


_CUSTOMER_DATA_TERMS = re.compile(
    r"\b(?:customers?|accounts?|transactions?|alerts?|devices?|"
    r"connected entities|connections?|relationships?|timeline|history)\b",
    re.IGNORECASE,
)
_EVIDENCE_ACTION = re.compile(
    r"\b(?:show|list|retrieve|fetch|get|find|view|display|see|check|"
    r"how many|what\s+(?:transactions?|alerts?|accounts?|devices?|"
    r"connections?|timeline|history)\s+(?:does|do|has|have))\b",
    re.IGNORECASE,
)
_INVESTIGATION_INTENT = re.compile(
    r"\b(?:investigat(?:e|es|ed|ing|ion)|assess|assessment|"
    r"review|evaluate|examine)\b.{0,80}\b(?:customer|case|activity|"
    r"fraud|risk|suspicious)\b|"
    r"\b(?:customer|fraud|risk|suspicious activity)\b.{0,80}"
    r"\b(?:investigat(?:e|ion|ing)|assess|review|evaluate|examine)\b|"
    r"\b(?:investigat(?:e|ion|ing)|assess|review|evaluate|examine)\b",
    re.IGNORECASE,
)
_POLICY_INTENT = re.compile(
    r"\b(?:policy|policies|guidelines?|guidance|procedure|procedures|"
    r"alert handling|transaction monitoring|how should .* handle|"
    r"how are .* handled|what should .* do|what steps)\b",
    re.IGNORECASE,
)
_POLICY_QUESTION = re.compile(
    r"^\s*(?:how should|what should|what steps|how are .{0,80} handled|"
    r"what is|what are|what does .{0,80} mean)\b",
    re.IGNORECASE,
)
_FRAUD_DOMAIN = re.compile(
    r"\b(?:fraud|investigat\w*|suspicious|risk|alert|transaction|"
    r"monitoring|shared[- ]device|accounts?|customers?|evidence|escalat\w*)\b",
    re.IGNORECASE,
)
_ANALYSIS_INTENT = re.compile(
    r"\b(?:analy[sz]e|analysis|patterns?|pattern analysis|"
    r"indicators?|transaction behavior|transaction behaviour|"
    r"activity patterns?|correlat\w*|risk factors?|risk assessment|"
    r"risk score|risk classification|fraud score|compar(?:e|ison))\b|"
    r"\b(?:why|explain|describe)\b.{0,80}\b(?:risk|fraud score)\b",
    re.IGNORECASE,
)
_PROGRAMMING_INTENT = re.compile(
    r"\b(?:python|programming|coding|code|software|"
    r"develop(?:ment)?|build(?:ing)?|product development|"
    r"products?|scalable product|web app|application development)\b",
    re.IGNORECASE,
)
_COMPREHENSIVE_INTENT = re.compile(
    r"\b(?:comprehensive|complete|full|all available|entire|whole)\b.*"
    r"\b(?:investigat(?:e|ion)|fraud assessment|suspicious activity|analysis)\b|"
    r"\b(?:investigat(?:e|ion)|analy[sz]e)\b.*"
    r"\b(?:comprehensive|complete|full|all available|entire|whole)\b",
    re.IGNORECASE,
)
_RISK_ASSESSMENT_INTENT = re.compile(
    r"\b(?:risk(?:\s+level)?|how risky|risk assessment|risk score)\b",
    re.IGNORECASE,
)
_TRANSACTION_HISTORY_INTENT = re.compile(
    r"\b(?:latest|recent|show|list|history|transactions?)\b",
    re.IGNORECASE,
)
_TRANSACTION_ANALYSIS_INTENT = re.compile(
    r"\b(?:unusual|suspicious|anomal(?:y|ies)|transaction patterns?|activity patterns?|"
    r"any suspicious transactions?)\b",
    re.IGNORECASE,
)
_CONNECTED_DEVICES_INTENT = re.compile(
    r"\b(?:devices?|shared[- ]device)\b.*\b(?:connected|linked|associated|shares?)\b|"
    r"\b(?:connected|linked|associated)\b.*\bdevices?\b",
    re.IGNORECASE,
)
_CONNECTED_ACCOUNTS_INTENT = re.compile(
    r"\b(?:accounts?|accounts? linked|linked accounts?|suspicious accounts?)\b.*"
    r"\b(?:connected|linked|associated)\b|"
    r"\b(?:connected|linked|associated)\b.*\baccounts?\b",
    re.IGNORECASE,
)
_ALERT_LOOKUP_INTENT = re.compile(
    r"\b(?:alerts?|what alerts?|show alerts?|exist(?:s)? for)\b",
    re.IGNORECASE,
)
_CUSTOMER_OVERVIEW_INTENT = re.compile(
    r"^\s*(?:tell me|give me|what can you tell me|overview|summarize|summary)\b.*"
    r"(?:about|of)?\s*(?:customer\s*)?[cC]\d{4}\b|"
    r"^\s*(?:tell me|give me|overview|summarize|summary)\b.*\b(?:customer|overview)\b",
    re.IGNORECASE,
)
_FOLLOW_UP_REFERENCE = re.compile(
    r"\b(?:their|them|that|those|this|which|same customer|that customer|this customer|"
    r"those transactions|those alerts|what about|further|more|"
    r"continue|also)\b",
    re.IGNORECASE,
)


def _role(value: str | UserRole) -> UserRole:
    if isinstance(value, UserRole):
        return value
    normalized = value.strip().casefold().replace("-", "_")
    if normalized in {"admin", "administrator", "investigator", "investigator_user"}:
        return UserRole.ADMIN
    if normalized in {"support", "support_user"}:
        return UserRole.SUPPORT
    return UserRole.UNKNOWN


def _context_customer_id(context: ConversationContext | None) -> str | None:
    if context is None or not context.reliable or not context.customer_id:
        return None
    customer_ids = extract_customer_ids("", context.customer_id)
    return customer_ids[0] if customer_ids else None


def classify_query(
    query: str,
    role: str | UserRole,
    context: ConversationContext | None = None,
) -> QueryClassification:
    """Classify a query deterministically without inference or external calls."""
    normalized = " ".join(
        unicodedata.normalize("NFKC", query).casefold().split()
    )
    selected_role = _role(role)
    customer_ids = extract_customer_ids(normalized)
    customer_id = customer_ids[0] if customer_ids else None
    unsupported_ids = extract_unsupported_identifiers(normalized)
    context_id = _context_customer_id(context)
    explicit_policy_intent = bool(_POLICY_INTENT.search(normalized))
    explicit_evidence = bool(
        _CUSTOMER_DATA_TERMS.search(normalized)
        and _EVIDENCE_ACTION.search(normalized)
    )
    follow_up = bool(_FOLLOW_UP_REFERENCE.search(normalized))
    investigation_intent = bool(_INVESTIGATION_INTENT.search(normalized))
    has_customer_reference = bool(
        _CUSTOMER_DATA_TERMS.search(normalized)
        or customer_ids
        or unsupported_ids
        or investigation_intent
        or (follow_up and context_id is not None)
    )
    analysis_intent = bool(
        _ANALYSIS_INTENT.search(normalized)
        and (_FRAUD_DOMAIN.search(normalized) or customer_ids)
    )
    programming_intent = bool(_PROGRAMMING_INTENT.search(normalized))
    policy_intent = explicit_policy_intent or bool(
        _POLICY_QUESTION.search(normalized)
        and _FRAUD_DOMAIN.search(normalized)
        and not programming_intent
    )
    comprehensive_intent = bool(_COMPREHENSIVE_INTENT.search(normalized))
    risk_intent = bool(_RISK_ASSESSMENT_INTENT.search(normalized))
    transaction_history_intent = bool(
        _TRANSACTION_HISTORY_INTENT.search(normalized)
        and (customer_ids or context_id is not None)
    )
    transaction_analysis_intent = bool(
        _TRANSACTION_ANALYSIS_INTENT.search(normalized)
        and not re.search(r"\b(?:assess|investigat(?:e|ion|ing)|why)\b", normalized, re.I)
        and bool(customer_ids or context_id is not None)
    )
    connected_devices_intent = bool(_CONNECTED_DEVICES_INTENT.search(normalized))
    connected_accounts_intent = bool(_CONNECTED_ACCOUNTS_INTENT.search(normalized))
    alert_lookup_intent = bool(_ALERT_LOOKUP_INTENT.search(normalized))
    customer_overview_intent = bool(
        _CUSTOMER_OVERVIEW_INTENT.search(normalized)
        or (customer_ids and re.search(r"^\s*tell me(?: about)?\b", normalized, re.I))
    )

    if not normalized:
        return QueryClassification(
            QueryCategory.CLARIFICATION_REQUIRED,
            "unknown",
            selected_role,
            None,
            QueryAction.CLARIFY,
            ("question",),
            "empty_query",
        )

    if programming_intent and not explicit_policy_intent:
        return QueryClassification(
            QueryCategory.UNSUPPORTED_QUERY,
            "unsupported_programming_request",
            selected_role,
            customer_id,
            QueryAction.REJECT,
            (),
            "programming_outside_supported_scope",
        )

    if policy_intent and not explicit_evidence:
        return QueryClassification(
            QueryCategory.FRAUD_POLICY,
            "fraud_policy",
            selected_role,
            customer_id,
            QueryAction.RETRIEVE_POLICY,
            (),
            "policy_guidance_intent",
        )

    customer_targeted_intent = bool(
        comprehensive_intent
        or risk_intent
        or transaction_history_intent
        or transaction_analysis_intent
        or connected_devices_intent
        or connected_accounts_intent
        or alert_lookup_intent
        or customer_overview_intent
    )
    if selected_role is UserRole.SUPPORT and customer_targeted_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        intent = (
            "comprehensive_investigation" if comprehensive_intent
            else "customer_overview" if customer_overview_intent
            else "customer_evidence"
        )
        return QueryClassification(
            QueryCategory.UNSUPPORTED_QUERY,
            intent,
            selected_role,
            resolved_id,
            QueryAction.REJECT,
            (),
            "role_scope_customer_data_denied",
        )

    if comprehensive_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        if resolved_id:
            return QueryClassification(
                QueryCategory.CUSTOMER_INVESTIGATION,
                "comprehensive_investigation",
                selected_role,
                resolved_id,
                QueryAction.RUN_INVESTIGATION,
                (),
                "explicit_comprehensive_investigation",
            )
        return QueryClassification(
            QueryCategory.CLARIFICATION_REQUIRED,
            "comprehensive_investigation",
            selected_role,
            None,
            QueryAction.CLARIFY,
            ("customer_id",),
            "comprehensive_investigation_target_missing",
        )

    if risk_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        if resolved_id:
            return QueryClassification(
                QueryCategory.CUSTOMER_EVIDENCE,
                "risk_assessment",
                selected_role,
                resolved_id,
                QueryAction.RETRIEVE_RISK_ASSESSMENT,
                (),
                "targeted_risk_assessment",
            )
        return QueryClassification(
            QueryCategory.CLARIFICATION_REQUIRED,
            "risk_assessment",
            selected_role,
            None,
            QueryAction.CLARIFY,
            ("customer_id",),
            "risk_assessment_target_missing",
        )

    if connected_devices_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        return QueryClassification(
            QueryCategory.CUSTOMER_EVIDENCE if resolved_id else QueryCategory.CLARIFICATION_REQUIRED,
            "connected_devices",
            selected_role,
            resolved_id,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE if resolved_id else QueryAction.CLARIFY,
            () if resolved_id else ("customer_id",),
            "targeted_connected_devices",
        )

    if connected_accounts_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        return QueryClassification(
            QueryCategory.CUSTOMER_EVIDENCE if resolved_id else QueryCategory.CLARIFICATION_REQUIRED,
            "connected_accounts",
            selected_role,
            resolved_id,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE if resolved_id else QueryAction.CLARIFY,
            () if resolved_id else ("customer_id",),
            "targeted_connected_accounts",
        )

    if alert_lookup_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        return QueryClassification(
            QueryCategory.CUSTOMER_EVIDENCE if resolved_id else QueryCategory.CLARIFICATION_REQUIRED,
            "alert_lookup",
            selected_role,
            resolved_id,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE if resolved_id else QueryAction.CLARIFY,
            () if resolved_id else ("customer_id",),
            "targeted_alert_lookup",
        )

    if transaction_analysis_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        return QueryClassification(
            QueryCategory.CUSTOMER_EVIDENCE if resolved_id else QueryCategory.CLARIFICATION_REQUIRED,
            "transaction_analysis",
            selected_role,
            resolved_id,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE if resolved_id else QueryAction.CLARIFY,
            () if resolved_id else ("customer_id",),
            "targeted_transaction_analysis",
        )

    if transaction_history_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        return QueryClassification(
            QueryCategory.CUSTOMER_EVIDENCE if resolved_id else QueryCategory.CLARIFICATION_REQUIRED,
            "transaction_history",
            selected_role,
            resolved_id,
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE if resolved_id else QueryAction.CLARIFY,
            () if resolved_id else ("customer_id",),
            "targeted_transaction_history",
        )

    if customer_overview_intent:
        resolved_id = customer_id or (context_id if follow_up else None)
        if resolved_id:
            return QueryClassification(
                QueryCategory.CLARIFICATION_REQUIRED,
                "customer_overview",
                selected_role,
                resolved_id,
                QueryAction.CLARIFY,
                ("requested_overview_detail",),
                "customer_overview_detail_ambiguous",
            )
        return QueryClassification(
            QueryCategory.CLARIFICATION_REQUIRED,
            "customer_overview",
            selected_role,
            None,
            QueryAction.CLARIFY,
            ("customer_id", "requested_overview_detail"),
            "customer_overview_missing_information",
        )

    if explicit_evidence or (
        follow_up
        and context_id is not None
        and _CUSTOMER_DATA_TERMS.search(normalized)
    ):
        intent = "customer_evidence"
        resolved_id = customer_id or (context_id if follow_up else None)
        category = (
            QueryCategory.CUSTOMER_EVIDENCE
            if resolved_id
            else QueryCategory.CLARIFICATION_REQUIRED
        )
        reason = "explicit_customer_evidence" if resolved_id else "evidence_target_missing"
        missing = () if resolved_id else ("customer_id",)
        action = (
            QueryAction.RETRIEVE_CUSTOMER_EVIDENCE
            if resolved_id
            else QueryAction.CLARIFY
        )
    elif policy_intent and _FRAUD_DOMAIN.search(normalized) and not programming_intent:
        intent = "fraud_policy"
        resolved_id = customer_id
        category = QueryCategory.FRAUD_POLICY
        reason = "policy_guidance_intent"
        missing = ()
        action = QueryAction.RETRIEVE_POLICY
    elif investigation_intent and has_customer_reference:
        intent = "customer_investigation"
        resolved_id = customer_id or (context_id if follow_up else None)
        category = (
            QueryCategory.CUSTOMER_INVESTIGATION
            if resolved_id
            else QueryCategory.CLARIFICATION_REQUIRED
        )
        reason = "explicit_investigation_intent" if resolved_id else "investigation_target_missing"
        missing = () if resolved_id else ("customer_id",)
        action = (
            QueryAction.RUN_INVESTIGATION
            if resolved_id
            else QueryAction.CLARIFY
        )
    elif analysis_intent:
        intent = "fraud_analysis"
        resolved_id = customer_id or (context_id if follow_up else None)
        category = QueryCategory.FRAUD_ANALYSIS
        reason = "fraud_analysis_intent"
        missing = () if resolved_id else ("customer_id_or_analysis_scope",)
        action = (
            QueryAction.ANALYZE_FRAUD
            if resolved_id
            else QueryAction.CLARIFY
        )
    elif (
        has_customer_reference
        or policy_intent
        or analysis_intent
        or (_FRAUD_DOMAIN.search(normalized) and not programming_intent)
    ):
        intent = "ambiguous_fraud_request"
        resolved_id = customer_id
        category = QueryCategory.CLARIFICATION_REQUIRED
        reason = "intent_or_target_ambiguous"
        missing = ("requested_action",) if resolved_id else (
            "requested_action",
            "customer_id_or_policy_topic",
        )
        action = QueryAction.CLARIFY
    else:
        return QueryClassification(
            QueryCategory.UNSUPPORTED_QUERY,
            "unsupported",
            selected_role,
            None,
            QueryAction.REJECT,
            (),
            "outside_fraud_domain",
        )

    if selected_role is UserRole.SUPPORT and category in {
        QueryCategory.CUSTOMER_INVESTIGATION,
        QueryCategory.CUSTOMER_EVIDENCE,
        QueryCategory.FRAUD_ANALYSIS,
    }:
        return QueryClassification(
            QueryCategory.UNSUPPORTED_QUERY,
            intent,
            selected_role,
            resolved_id,
            QueryAction.REJECT,
            (),
            "role_scope_customer_data_denied",
        )

    if selected_role is UserRole.UNKNOWN:
        return QueryClassification(
            QueryCategory.UNSUPPORTED_QUERY,
            intent,
            selected_role,
            resolved_id,
            QueryAction.REJECT,
            (),
            "unknown_role",
        )

    return QueryClassification(
        category,
        intent,
        selected_role,
        resolved_id,
        action,
        missing,
        reason,
    )


__all__ = [
    "ConversationContext",
    "QueryAction",
    "QueryCategory",
    "QueryClassification",
    "UserRole",
    "classify_query",
]
