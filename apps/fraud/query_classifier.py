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
_FOLLOW_UP_REFERENCE = re.compile(
    r"\b(?:their|them|that customer|this customer|same customer|"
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
