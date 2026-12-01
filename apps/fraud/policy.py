import re

from core.policy.default import DefaultPolicy, PolicyDecision
from apps.fraud.identity import DEFAULT_ACTOR, TRUSTED_ACTORS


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
            if resource_name in denied or (actor == "support_user" and resource_name == "fraud_graph"):
                return PolicyDecision(
                    False,
                    f"Access to {resource_type}:{resource_name} denied for actor {actor}",
                    policy_name="fraud",
                )
        return super().authorize_resource(actor, resource_type, resource_name, action, context)

__all__ = ["FraudPolicy"]
__all__ = ["FraudPolicy"]
