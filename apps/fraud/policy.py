import re

from core.policy.default import DefaultPolicy, PolicyDecision
from apps.fraud.identity import DEFAULT_ACTOR, TRUSTED_ACTORS

_CUSTOMER_ID = re.compile(
    r"\b(?:C|CUSTOMER)\s*[-#]?\s*\d{4,}\b",
    re.IGNORECASE,
)
_SUPPORT_POLICY_INTENT = re.compile(
    r"\b(?:policy|guidelines?|guidance|recommendations?|"
    r"how should|how to|steps to|what should|what does|"
    r"what are (?:the )?steps|what is|what are|tell me about|"
    r"information (?:about|on)|can you explain|"
    r"explain|describe|define|summari[sz]e)\b",
    re.IGNORECASE,
)
_SUPPORT_DIRECT_CUSTOMER_REFERENCE = re.compile(
    r"\b(?:the|this|that|my|their|his|her|last|latest|recent)\s+"
    r"(?:customer|account)\b|"
    r"\b(?:this|that|my|their|his|her|last|latest|recent)\s+"
    r"(?:transactions?|alerts?|payments?|cases?|devices?|graphs?|"
    r"records?|histories|activities|balances?|risk(?:\s+scores?|"
    r"\s+assessments?)?)\b|"
    r"\b(?:linked|related|associated|connected|specific|flagged)\s+"
    r"(?:customers?|accounts?|transactions?|alerts?|payments?|cases?|"
    r"devices?|records?|histories|activities|balances?|risk\s+scores?)\b|"
    r"\b(?:my|their|his|her)\s+"
    r"(?:transactions?|alerts?|payments?|cases?|devices?|accounts?)\b|"
    r"\b(?:customer|account|transaction|alert|payment|case|device|record)\s+"
    r"(?:id|number|record|details?)\b|"
    r"\b(?:customer|account|transaction|alert|payment|case|device)'s\b|"
    r"\bfor (?:the )?customer\b",
    re.IGNORECASE,
)
_SUPPORT_DATA_ACTION = re.compile(
    r"\b(?:investigat(?:e|es|ed|ing)|show(?:s|ing)?|"
    r"list(?:s|ed|ing)?|retriev(?:e|es|ed|ing)|find(?:s|ing|found)?|"
    r"count(?:s|ed|ing)?|get|fetch(?:es|ed|ing)?|review(?:s|ed|ing)?|"
    r"analy[sz](?:e|es|ed|ing|is)|assess(?:es|ed|ing)?|"
    r"compar(?:e|es|ed|ing)|summari[sz](?:e|es|ed|ing)|"
    r"describ(?:e|es|ed|ing)|explain(?:s|ed|ing)?|"
    r"report(?:s|ed|ing)?|inspect(?:s|ed|ing)?|check(?:s|ed|ing)?|"
    r"trace(?:s|d|ing)?|look\s+up|provid(?:e|es|ed|ing)|"
    r"return(?:s|ed|ing)?|display(?:s|ed|ing)?)\b",
    re.IGNORECASE,
)
_SUPPORT_CUSTOMER_DATA_TERM = re.compile(
    r"\b(?:customers?|accounts?|transactions?|payments?|alerts?|"
    r"balances?|risk(?:\s+scores?)?|scores?|cases?|graphs?|devices?|"
    r"records?|histories|activities|investigation\s+reports?)\b",
    re.IGNORECASE,
)
_SUPPORT_EXPLICIT_POLICY_FRAMING = re.compile(
    r"\b(?:polic(?:y|ies)|guidelines?|procedure|guidance|recommendations?)\b",
    re.IGNORECASE,
)


def is_support_customer_data_request(query: str) -> bool:
    """Conservatively reject support requests that could retrieve customer data."""
    if _CUSTOMER_ID.search(query):
        return True

    normalized = query.strip()
    has_policy_intent = bool(_SUPPORT_POLICY_INTENT.search(normalized))
    has_direct_customer_reference = bool(
        _SUPPORT_DIRECT_CUSTOMER_REFERENCE.search(normalized)
    )
    has_data_action = bool(_SUPPORT_DATA_ACTION.search(normalized))
    has_customer_data_term = bool(_SUPPORT_CUSTOMER_DATA_TERM.search(normalized))
    has_explicit_policy_framing = bool(
        _SUPPORT_EXPLICIT_POLICY_FRAMING.search(normalized)
    )

    if has_direct_customer_reference:
        return True
    if not has_customer_data_term:
        return False
    if has_policy_intent and has_explicit_policy_framing and not has_data_action:
        return False
    return True


class FraudPolicy(DefaultPolicy):
    """Application-specific policy for fraud investigation resources.

    The Vexux core remains domain-neutral. This policy is a thin application-layer
    policy that can deny access to fraud investigations for particular actors.
    """

    default_actor = DEFAULT_ACTOR

    def __init__(self, deny_map=None):
        super().__init__()
        self.deny_map = deny_map or {}

    def validate_actor(self, actor):
        if actor not in TRUSTED_ACTORS:
            return PolicyDecision(False, "Actor identity is not registered.", "identity")
        return PolicyDecision(True, policy_name="identity")

    def authorize_execution(self, task, context):
        actor_decision = self.validate_actor(context.user_id)
        if not actor_decision.allowed:
            return actor_decision

        security_context = context.security_context
        if security_context is None:
            return PolicyDecision(True, policy_name="fraud")
        if security_context.actor_id != context.user_id:
            return PolicyDecision(False, "Authenticated actor identity conflicts with execution context.", "identity")

        if context.user_id == "support_user":
            capability = task.metadata.get("capability")
            resource = str(
                task.metadata.get("resource")
                or task.metadata.get("workflow")
                or task.input.get("workflow")
                or ""
            ).lower()
            if capability == "workflow" or resource in {
                "business_db",
                "customer_graph",
                "fraud_graph",
                "sql",
            }:
                return PolicyDecision(
                    False,
                    "Support access is limited to general conversation and policy reference material.",
                    "support_customer_data",
                )
            query = task.input.get("query")
            if isinstance(query, str) and is_support_customer_data_request(query):
                return PolicyDecision(
                    False,
                    "Support cannot access customer-specific fraud evidence.",
                    "support_customer_data",
                )

        customer_ids: set[str] = set()

        def collect(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in {"customer_id", "customer_ids", "node_id", "parameters", "params"}:
                        collect(item)
                    elif key == "query" and isinstance(item, str):
                        customer_ids.update(re.findall(r"\bC\d{4}\b", item.upper()))
                    elif isinstance(item, (dict, list, tuple)):
                        collect(item)
            elif isinstance(value, (list, tuple, set)):
                for item in value:
                    collect(item)
            elif isinstance(value, str):
                customer_ids.update(re.findall(r"\bC\d{4}\b", value.upper()))

        collect(task.input)
        if not customer_ids:
            return PolicyDecision(True, policy_name="fraud")

        claims = security_context.claims
        allowed_ids = claims.get("customer_ids", ())
        if not isinstance(allowed_ids, (list, tuple, set, frozenset)):
            allowed_ids = ()
        permitted = {item.upper() for item in allowed_ids if isinstance(item, str)}
        if claims.get("global_customer_access") is True or customer_ids.issubset(permitted):
            return PolicyDecision(True, policy_name="fraud_customer_scope")
        return PolicyDecision(
            False,
            "Authenticated identity is not authorized for every requested customer.",
            "fraud_customer_scope",
        )

    def authorize_resource(self, actor, resource_type, resource_name, action, context=None):
        actor_decision = self.validate_actor(actor)
        if not actor_decision.allowed:
            return actor_decision
        if resource_type == "knowledge_graph":
            denied = self.deny_map.get(resource_type, set())
            if resource_name in denied or (
                actor == "support_user"
                and resource_name in {"customer_graph", "fraud_graph"}
            ):
                if actor == "support_user" and resource_name in {
                    "customer_graph",
                    "fraud_graph",
                }:
                    return PolicyDecision(
                        False,
                        "Support cannot access customer_graph or fraud_graph.",
                        policy_name="fraud",
                    )
                return PolicyDecision(
                    False,
                    f"Access to {resource_type}:{resource_name} denied for actor {actor}",
                    policy_name="fraud",
                )
        if (
            actor == "support_user"
            and resource_type == "knowledge_source"
            and resource_name != "rag"
        ):
            return PolicyDecision(
                False,
                f"Access to {resource_type}:{resource_name} denied for actor {actor}",
                policy_name="fraud",
            )
        return super().authorize_resource(actor, resource_type, resource_name, action, context)

__all__ = ["FraudPolicy"]
__all__ = ["FraudPolicy"]
