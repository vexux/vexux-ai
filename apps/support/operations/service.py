"""Validation and workflow rules for Support cases and Investigator referrals."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from apps.support.operations.store import (
    OperationsConflictError,
    SupportOperationsStore,
)


_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}$")
_PRIORITIES = {"low", "normal", "high", "urgent"}
_STATUSES = {"open", "in_progress", "pending", "resolved", "closed"}
_ESCALATION_STATUSES = {"pending", "acknowledged", "resolved"}
_REFERRAL_STATUSES = {
    "submitted", "under_review", "accepted", "rejected",
    "more_information_requested", "completed",
}
_REFERRAL_CATEGORY = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")


class SupportOperationsInputError(ValueError):
    """A Support operations request violates its input contract."""


def _text(value: str, *, name: str, maximum: int, required: bool = True) -> str:
    if not isinstance(value, str):
        raise SupportOperationsInputError(f"{name} must be text.")
    normalized = unicodedata.normalize("NFC", value).strip()
    if required and not normalized:
        raise SupportOperationsInputError(f"{name} is required.")
    if len(normalized) > maximum or "\x00" in normalized:
        raise SupportOperationsInputError(f"{name} is invalid.")
    return normalized


class SupportOperationsService:
    def __init__(
        self,
        store: SupportOperationsStore,
        *,
        referral_categories: tuple[str, ...] = (),
        escalation_recipients: tuple[str, ...] = (),
    ) -> None:
        if any(not _REFERRAL_CATEGORY.fullmatch(item) for item in referral_categories):
            raise ValueError("Support referral categories contain an invalid value.")
        if len(set(referral_categories)) != len(referral_categories):
            raise ValueError("Support referral categories must be unique.")
        if any(not _SAFE_IDENTIFIER.fullmatch(item) for item in escalation_recipients):
            raise ValueError("Support escalation recipients contain an invalid value.")
        if len({item.casefold() for item in escalation_recipients}) != len(
            escalation_recipients
        ):
            raise ValueError("Support escalation recipients must be unique.")
        self.store = store
        self.referral_categories = referral_categories
        self.escalation_recipients = escalation_recipients

    @staticmethod
    def _identity(actor_id: str) -> str:
        normalized = _text(actor_id, name="Authenticated employee identity", maximum=128)
        if not _SAFE_IDENTIFIER.fullmatch(normalized):
            raise SupportOperationsInputError("Authenticated employee identity is invalid.")
        return normalized.casefold()

    def create_case(
        self,
        actor_id: str,
        *,
        title: str,
        description: str,
        category: str,
        priority: str = "normal",
    ) -> dict[str, Any]:
        title = _text(title, name="Case title", maximum=160)
        description = _text(description, name="Case description", maximum=4000)
        category = _text(category, name="Case category", maximum=64)
        priority = _text(priority, name="Case priority", maximum=16).lower()
        if priority not in _PRIORITIES:
            raise SupportOperationsInputError("Case priority is not supported.")
        return self.store.create_case(
            title=title,
            description=description,
            category=category,
            priority=priority,
            actor_id=self._identity(actor_id),
            customer_reference=None,
        )

    def list_cases(
        self,
        actor_id: str,
        *,
        status: str | None = None,
        priority: str | None = None,
        assigned_to: str | None = None,
        escalation_status: str | None = None,
        referral_status: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        if status is not None and status not in _STATUSES:
            raise SupportOperationsInputError("Case status filter is not supported.")
        if priority is not None and priority not in _PRIORITIES:
            raise SupportOperationsInputError("Case priority filter is not supported.")
        if escalation_status is not None and escalation_status not in _ESCALATION_STATUSES:
            raise SupportOperationsInputError("Escalation status filter is not supported.")
        if referral_status is not None and referral_status not in _REFERRAL_STATUSES:
            raise SupportOperationsInputError("Referral status filter is not supported.")
        if query is not None:
            query = _text(query, name="Case search query", maximum=100)
        if assigned_to is not None:
            assigned_to = self._identity(assigned_to)
        return self.store.list_cases(
            self._identity(actor_id),
            status=status,
            priority=priority,
            assigned_to=assigned_to,
            escalation_status=escalation_status,
            referral_status=referral_status,
            query=query,
        )

    def get_case(self, case_id: str, actor_id: str) -> dict[str, Any]:
        return self.store.get_case(
            _text(case_id, name="Case ID", maximum=128),
            self._identity(actor_id),
        )

    def get_overview(self, actor_id: str) -> dict[str, Any]:
        return self.store.get_overview(self._identity(actor_id))

    def update_case(
        self,
        case_id: str,
        actor_id: str,
        **updates: str | None,
    ) -> dict[str, Any]:
        selected: dict[str, str | None] = {}
        for field in ("title", "description", "category"):
            if field in updates and updates[field] is not None:
                selected[field] = _text(
                    updates[field] or "",
                    name=f"Case {field}",
                    maximum={"title": 160, "description": 4000, "category": 64}[field],
                )
        if updates.get("priority") is not None:
            priority = _text(updates["priority"] or "", name="Case priority", maximum=16).lower()
            if priority not in _PRIORITIES:
                raise SupportOperationsInputError("Case priority is not supported.")
            selected["priority"] = priority
        if updates.get("status") is not None:
            status = _text(updates["status"] or "", name="Case status", maximum=32).lower()
            if status not in _STATUSES:
                raise SupportOperationsInputError("Case status is not supported.")
            selected["status"] = status
        return self.store.update_case(
            _text(case_id, name="Case ID", maximum=128),
            self._identity(actor_id),
            updates=selected,
        )

    def assign_case(
        self,
        case_id: str,
        actor_id: str,
        assignee_id: str,
        scopes: frozenset[str],
    ) -> dict[str, Any]:
        target = self._identity(assignee_id)
        actor = self._identity(actor_id)
        if target != actor and f"support:case:assign:{target}" not in scopes:
            raise PermissionError("The target employee is not authorized for assignment.")
        return self.store.assign_case(
            _text(case_id, name="Case ID", maximum=128),
            actor,
            target,
        )

    def add_note(self, case_id: str, actor_id: str, content: str) -> dict[str, Any]:
        note = _text(content, name="Internal note", maximum=4000)
        return self.store.add_note(
            _text(case_id, name="Case ID", maximum=128),
            self._identity(actor_id),
            note,
        )

    def create_escalation(
        self,
        case_id: str,
        actor_id: str,
        *,
        reason: str,
        recipient_id: str,
    ) -> dict[str, Any]:
        reason = _text(reason, name="Escalation reason", maximum=1000)
        recipient = _text(recipient_id, name="Escalation recipient", maximum=128)
        if recipient not in self.escalation_recipients:
            raise SupportOperationsInputError(
                "The escalation recipient is not configured as an approved recipient."
            )
        return self.store.create_escalation(
            _text(case_id, name="Case ID", maximum=128),
            self._identity(actor_id),
            reason,
            recipient,
        )

    def transition_escalation(
        self,
        escalation_id: str,
        actor_id: str,
        target_status: str,
        scopes: frozenset[str],
    ) -> dict[str, Any]:
        selected_id = _text(escalation_id, name="Escalation ID", maximum=128)
        escalation = self.store.get_escalation(selected_id)
        recipient = escalation["recipient_id"]
        if recipient not in self.escalation_recipients:
            raise PermissionError("The escalation recipient is not configured.")
        if (
            self._identity(actor_id) != recipient.casefold()
            and f"support:escalation:manage:{recipient}" not in scopes
        ):
            raise PermissionError("The authenticated employee cannot manage this escalation.")
        if target_status not in {"acknowledged", "resolved"}:
            raise SupportOperationsInputError("Escalation status is not supported.")
        return self.store.transition_escalation(
            selected_id,
            self._identity(actor_id),
            recipient,
            target_status,
        )

    def create_referral(
        self,
        case_id: str,
        actor_id: str,
        *,
        reason: str,
        category: str,
        contextual_summary: str,
    ) -> dict[str, Any]:
        if not self.referral_categories:
            raise SupportOperationsInputError(
                "Fraud referral categories have not been approved and configured."
            )
        reason = _text(reason, name="Referral reason", maximum=500)
        summary = _text(
            contextual_summary,
            name="Referral contextual summary",
            maximum=2000,
        )
        if category not in self.referral_categories:
            raise SupportOperationsInputError("Referral category is not approved.")
        return self.store.create_referral(
            _text(case_id, name="Case ID", maximum=128),
            self._identity(actor_id),
            reason=reason,
            category=category,
            contextual_summary=summary,
        )

    def list_referrals_for_case(
        self,
        case_id: str,
        actor_id: str,
    ) -> list[dict[str, Any]]:
        return self.store.list_referrals_for_case(
            _text(case_id, name="Case ID", maximum=128),
            self._identity(actor_id),
        )

    def respond_to_referral(
        self,
        referral_id: str,
        actor_id: str,
        response: str,
    ) -> dict[str, Any]:
        return self.store.respond_to_referral(
            _text(referral_id, name="Referral ID", maximum=128),
            self._identity(actor_id),
            _text(response, name="Permitted referral response", maximum=2000),
        )

    def list_investigator_referrals(
        self,
        actor_id: str,
        *,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        if status is not None and status not in {
            "submitted", "under_review", "accepted", "rejected",
            "more_information_requested", "completed",
        }:
            raise SupportOperationsInputError("Referral status filter is not supported.")
        return self.store.list_investigator_referrals(
            self._identity(actor_id),
            status=status,
        )

    def get_investigator_referral(
        self,
        referral_id: str,
        actor_id: str,
    ) -> dict[str, Any]:
        return self.store.get_investigator_referral(
            _text(referral_id, name="Referral ID", maximum=128),
            self._identity(actor_id),
        )

    def transition_referral(
        self,
        referral_id: str,
        actor_id: str,
        *,
        event_type: str,
        message: str | None = None,
        investigator_id: str | None = None,
    ) -> dict[str, Any]:
        targets = {
            "start_review": "under_review",
            "accept": "accepted",
            "reject": "rejected",
            "request_information": "more_information_requested",
            "complete": "completed",
        }
        if event_type not in targets:
            raise SupportOperationsInputError("Referral action is not supported.")
        if event_type in {"reject", "request_information"}:
            message = _text(
                message or "",
                name="Referral action reason",
                maximum=1000,
            )
        elif message is not None:
            message = _text(message, name="Referral message", maximum=1000)
        investigator = (
            self._identity(investigator_id)
            if investigator_id is not None
            else None
        )
        return self.store.transition_referral(
            _text(referral_id, name="Referral ID", maximum=128),
            self._identity(actor_id),
            event_type=event_type,
            target_status=targets[event_type],
            message=message,
            investigator_id=investigator,
        )

    def assign_referral(
        self,
        referral_id: str,
        actor_id: str,
        investigator_id: str,
        scopes: frozenset[str],
    ) -> dict[str, Any]:
        target = self._identity(investigator_id)
        if (
            self._identity(actor_id) != target
            and f"fraud:referral:assign:{target}" not in scopes
        ):
            raise PermissionError("The target Investigator is not authorized for assignment.")
        referral = self.get_investigator_referral(referral_id, actor_id)
        if referral["status"] != "accepted":
            raise OperationsConflictError("Only accepted referrals can be assigned.")
        return self.store.transition_referral(
            _text(referral_id, name="Referral ID", maximum=128),
            self._identity(actor_id),
            event_type="assign",
            target_status="accepted",
            message=None,
            investigator_id=target,
        )
