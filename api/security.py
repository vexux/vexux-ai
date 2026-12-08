"""Fail-closed identity boundary for API requests.

An ASGI authentication middleware must populate ``scope["user"]`` and
``scope["auth"]``. The local demo middleware is implemented separately; this
module remains the authorization boundary for every protected API route.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from fastapi import Depends, HTTPException, Request

from core.contracts.identity import SecurityContext


_CUSTOMER_SCOPE = re.compile(r"^fraud:customer:(\*|C\d{4})$")
_ROLE_ACTORS = {
    "fraud:investigator": "investigator",
    "fraud:support": "support_user",
}


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    actor_id: str
    security_context: SecurityContext
    scopes: frozenset[str]

    @property
    def identity_key(self) -> str:
        """Return the stable authenticated subject used to own user data."""
        subject = self.security_context.claims.get("subject")
        if not isinstance(subject, str) or not subject.strip():
            raise HTTPException(status_code=401, detail="Authentication is required.")
        return subject.strip().casefold()

    @property
    def customer_ids(self) -> frozenset[str]:
        return frozenset(
            match.group(1)
            for scope in self.scopes
            if (match := _CUSTOMER_SCOPE.fullmatch(scope))
            and match.group(1) != "*"
        )

    @property
    def has_global_customer_access(self) -> bool:
        return "fraud:customer:*" in self.scopes

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            raise HTTPException(status_code=403, detail="Access is not authorized.")

    def require_actor(self, actor_id: str) -> None:
        if self.actor_id != actor_id:
            raise HTTPException(status_code=403, detail="Access is not authorized.")

    def require_customer_access(self, customer_ids: list[str]) -> None:
        requested = {customer_id.upper() for customer_id in customer_ids}
        if requested and not self.has_global_customer_access and not requested.issubset(
            self.customer_ids
        ):
            raise HTTPException(status_code=403, detail="Access is not authorized.")

    def require_global_customer_access(self) -> None:
        if not self.has_global_customer_access:
            raise HTTPException(status_code=403, detail="Access is not authorized.")


def get_authenticated_principal(request: Request) -> AuthenticatedPrincipal:
    """Resolve trusted ASGI identity/scopes or reject the request."""
    user = request.scope.get("user")
    auth = request.scope.get("auth")
    if user is None or not bool(getattr(user, "is_authenticated", False)):
        raise HTTPException(status_code=401, detail="Authentication is required.")

    scopes = frozenset(
        scope
        for scope in getattr(auth, "scopes", ())
        if isinstance(scope, str) and scope
    )
    actor_id = (
        "support_user"
        if "fraud:support" in scopes
        else "investigator"
        if "fraud:investigator" in scopes
        else None
    )
    if actor_id is None:
        raise HTTPException(status_code=403, detail="Access is not authorized.")

    subject = getattr(user, "username", None) or getattr(user, "display_name", None)
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(status_code=401, detail="Authentication is required.")

    role = next(scope for scope, actor in _ROLE_ACTORS.items() if actor == actor_id)
    context = SecurityContext(
        actor_id=actor_id,
        roles=(role,),
        claims={
            "subject": subject,
            "scopes": tuple(sorted(scopes)),
            "customer_ids": tuple(
                sorted(
                    match.group(1)
                    for scope in scopes
                    if (match := _CUSTOMER_SCOPE.fullmatch(scope))
                    and match.group(1) != "*"
                )
            ),
            "global_customer_access": "fraud:customer:*" in scopes,
        },
        authentication_method="asgi-authentication",
    )
    return AuthenticatedPrincipal(actor_id, context, scopes)


def get_investigator_principal(
    principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
) -> AuthenticatedPrincipal:
    """Require the investigator capability before route dependencies execute."""
    principal.require_actor("investigator")
    principal.require_scope("fraud:investigator")
    return principal


def get_support_principal(
    principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
) -> AuthenticatedPrincipal:
    """Require the dedicated Support capability before route dependencies execute."""
    principal.require_actor("support_user")
    principal.require_scope("fraud:support")
    return principal


def get_support_conversation_read_principal(
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
) -> AuthenticatedPrincipal:
    """Require Support conversation-read authorization before data dependencies."""
    principal.require_scope("support:conversation:read")
    return principal


def get_support_policy_manager_principal(
    principal: AuthenticatedPrincipal = Depends(get_support_principal),
) -> AuthenticatedPrincipal:
    """Require the unassigned policy-management capability for document writes."""
    principal.require_scope("support:policy:manage")
    return principal


def _require_conversation_scope(
    principal: AuthenticatedPrincipal,
    action: str,
) -> AuthenticatedPrincipal:
    if principal.actor_id == "support_user":
        principal.require_scope("fraud:support")
        principal.require_scope(f"support:conversation:{action}")
    elif principal.actor_id == "investigator":
        principal.require_scope("fraud:investigator")
        principal.require_scope(f"fraud:conversation:{action}")
    else:
        raise HTTPException(status_code=403, detail="Access is not authorized.")
    return principal


def get_conversation_read_principal(
    principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
) -> AuthenticatedPrincipal:
    """Authorize conversation reads before the conversation store is resolved."""
    return _require_conversation_scope(principal, "read")


def get_conversation_write_principal(
    principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
) -> AuthenticatedPrincipal:
    """Authorize conversation writes before the conversation store is resolved."""
    return _require_conversation_scope(principal, "write")


def get_status_principal(
    principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
) -> AuthenticatedPrincipal:
    """Require the narrowly scoped system-status capability."""
    principal.require_scope("fraud:status:read")
    return principal
