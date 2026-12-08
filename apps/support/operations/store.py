"""Durable, transactional persistence for Support operational workflows."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Generator
import uuid


SCHEMA_VERSION = 1


class OperationsNotFoundError(LookupError):
    """The resource does not exist or is outside the caller's access boundary."""


class OperationsConflictError(ValueError):
    """The requested operation conflicts with current workflow state."""


class SupportOperationsStore:
    """Versioned SQLite store; migrations only create or extend schema."""

    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path).expanduser()
        if not self.database_path.is_absolute():
            self.database_path = Path.cwd() / self.database_path
        self._ensure_schema()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _connect(self) -> sqlite3.Connection:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.database_path), timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection, None, None]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _ensure_schema(self) -> None:
        with self._connect() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Support operations database schema {version} is newer than "
                    f"this application supports ({SCHEMA_VERSION})."
                )
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS support_cases (
                    case_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    category TEXT NOT NULL,
                    priority TEXT NOT NULL
                        CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
                    status TEXT NOT NULL
                        CHECK (status IN (
                            'open', 'in_progress', 'pending', 'resolved', 'closed'
                        )),
                    created_by TEXT NOT NULL,
                    assigned_to TEXT,
                    customer_reference TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_support_cases_owner_updated
                    ON support_cases(created_by, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_support_cases_assignee_updated
                    ON support_cases(assigned_to, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_support_cases_status_priority
                    ON support_cases(status, priority, updated_at DESC);

                CREATE TABLE IF NOT EXISTS support_case_assignments (
                    assignment_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES support_cases(case_id)
                        ON DELETE CASCADE,
                    assigned_by TEXT NOT NULL,
                    previous_assignee TEXT,
                    new_assignee TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_case_assignments_case
                    ON support_case_assignments(case_id, created_at);

                CREATE TABLE IF NOT EXISTS support_case_notes (
                    note_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES support_cases(case_id)
                        ON DELETE CASCADE,
                    author_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_case_notes_case
                    ON support_case_notes(case_id, created_at);

                CREATE TABLE IF NOT EXISTS support_case_activity (
                    activity_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES support_cases(case_id)
                        ON DELETE CASCADE,
                    actor_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    from_value TEXT,
                    to_value TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_case_activity_case
                    ON support_case_activity(case_id, created_at);

                CREATE TABLE IF NOT EXISTS support_case_escalations (
                    escalation_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES support_cases(case_id)
                        ON DELETE CASCADE,
                    reason TEXT NOT NULL,
                    recipient_id TEXT NOT NULL,
                    status TEXT NOT NULL
                        CHECK (status IN ('pending', 'acknowledged', 'resolved')),
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_escalations_case
                    ON support_case_escalations(case_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_escalations_recipient
                    ON support_case_escalations(recipient_id, status, created_at);

                CREATE TABLE IF NOT EXISTS fraud_referrals (
                    referral_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES support_cases(case_id)
                        ON DELETE CASCADE,
                    reason TEXT NOT NULL,
                    category TEXT NOT NULL,
                    contextual_summary TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN (
                        'submitted', 'under_review', 'accepted', 'rejected',
                        'more_information_requested', 'completed'
                    )),
                    assigned_investigator TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_referrals_status
                    ON fraud_referrals(status, created_at);
                CREATE INDEX IF NOT EXISTS idx_referrals_case
                    ON fraud_referrals(case_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_referrals_investigator
                    ON fraud_referrals(assigned_investigator, status);

                CREATE TABLE IF NOT EXISTS support_referral_events (
                    event_id TEXT PRIMARY KEY,
                    referral_id TEXT NOT NULL REFERENCES fraud_referrals(referral_id)
                        ON DELETE CASCADE,
                    actor_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT,
                    message TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_referral_events_referral
                    ON support_referral_events(referral_id, created_at);

                CREATE TABLE IF NOT EXISTS support_operations_audit (
                    audit_id TEXT PRIMARY KEY,
                    actor_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resource_type TEXT NOT NULL,
                    resource_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    metadata_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_support_ops_audit_resource
                    ON support_operations_audit(resource_type, resource_id, timestamp);
                CREATE INDEX IF NOT EXISTS idx_support_ops_audit_actor
                    ON support_operations_audit(actor_id, timestamp);
                """
            )
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @staticmethod
    def _dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    @staticmethod
    def _audit(
        connection: sqlite3.Connection,
        *,
        actor_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        timestamp: str,
        outcome: str = "success",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO support_operations_audit (
                audit_id, actor_id, action, resource_type, resource_id,
                timestamp, outcome, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                actor_id,
                action,
                resource_type,
                resource_id,
                timestamp,
                outcome,
                json.dumps(metadata or {}, sort_keys=True, separators=(",", ":")),
            ),
        )

    @staticmethod
    def _activity(
        connection: sqlite3.Connection,
        *,
        case_id: str,
        actor_id: str,
        event_type: str,
        timestamp: str,
        from_value: str | None = None,
        to_value: str | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO support_case_activity (
                activity_id, case_id, actor_id, event_type, from_value,
                to_value, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                case_id,
                actor_id,
                event_type,
                from_value,
                to_value,
                timestamp,
            ),
        )

    @staticmethod
    def _touch_case(
        connection: sqlite3.Connection,
        case_id: str,
        timestamp: str,
    ) -> None:
        connection.execute(
            "UPDATE support_cases SET updated_at = ? WHERE case_id = ?",
            (timestamp, case_id),
        )

    @staticmethod
    def _case_for_actor(
        connection: sqlite3.Connection,
        case_id: str,
        actor_id: str,
    ) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT * FROM support_cases
            WHERE case_id = ? AND (created_by = ? OR assigned_to = ?)
            """,
            (case_id, actor_id, actor_id),
        ).fetchone()
        if row is None:
            raise OperationsNotFoundError(case_id)
        return row

    def create_case(
        self,
        *,
        title: str,
        description: str,
        category: str,
        priority: str,
        actor_id: str,
        customer_reference: str | None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        case_id = str(uuid.uuid4())
        with self._transaction() as connection:
            connection.execute(
                """
                INSERT INTO support_cases (
                    case_id, title, description, category, priority, status,
                    created_by, assigned_to, customer_reference, created_at,
                    updated_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, NULL)
                """,
                (
                    case_id, title, description, category, priority,
                    actor_id, actor_id, customer_reference, now, now,
                ),
            )
            connection.execute(
                """
                INSERT INTO support_case_assignments (
                    assignment_id, case_id, assigned_by, previous_assignee,
                    new_assignee, created_at
                ) VALUES (?, ?, ?, NULL, ?, ?)
                """,
                (str(uuid.uuid4()), case_id, actor_id, actor_id, now),
            )
            self._activity(
                connection,
                case_id=case_id,
                actor_id=actor_id,
                event_type="case_created",
                timestamp=now,
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action="case_created",
                resource_type="support_case",
                resource_id=case_id,
                timestamp=now,
            )
            row = connection.execute(
                "SELECT * FROM support_cases WHERE case_id = ?", (case_id,)
            ).fetchone()
        return dict(row)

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
        clauses = ["(created_by = ? OR assigned_to = ?)"]
        values: list[Any] = [actor_id, actor_id]
        for field, value in (("status", status), ("priority", priority), ("assigned_to", assigned_to)):
            if value is not None:
                clauses.append(f"{field} = ?")
                values.append(value)
        if escalation_status is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM support_case_escalations e "
                "WHERE e.case_id = support_cases.case_id AND e.status = ?)"
            )
            values.append(escalation_status)
        if referral_status is not None:
            clauses.append(
                "EXISTS (SELECT 1 FROM fraud_referrals r "
                "WHERE r.case_id = support_cases.case_id AND r.status = ?)"
            )
            values.append(referral_status)
        if query is not None:
            clauses.append(
                "(title LIKE ? OR description LIKE ? OR category LIKE ?)"
            )
            pattern = f"%{query}%"
            values.extend((pattern, pattern, pattern))
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM support_cases WHERE "
                + " AND ".join(clauses)
                + " ORDER BY updated_at DESC, case_id",
                values,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_overview(self, actor_id: str) -> dict[str, Any]:
        visibility = "(created_by = ? OR assigned_to = ?)"
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT
                    COUNT(*) AS case_count,
                    COALESCE(SUM(
                        CASE WHEN status IN ('open', 'in_progress', 'pending')
                        THEN 1 ELSE 0 END
                    ), 0) AS open_case_count
                FROM support_cases
                WHERE {visibility}
                """,
                (actor_id, actor_id),
            ).fetchone()
            escalation_row = connection.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM support_case_escalations e
                JOIN support_cases c ON c.case_id = e.case_id
                WHERE e.status = 'pending' AND {visibility.replace('created_by', 'c.created_by').replace('assigned_to', 'c.assigned_to')}
                """,
                (actor_id, actor_id),
            ).fetchone()
            referral_row = connection.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM fraud_referrals r
                JOIN support_cases c ON c.case_id = r.case_id
                WHERE r.status IN (
                    'submitted', 'under_review', 'accepted',
                    'more_information_requested'
                ) AND {visibility.replace('created_by', 'c.created_by').replace('assigned_to', 'c.assigned_to')}
                """,
                (actor_id, actor_id),
            ).fetchone()
            recent = connection.execute(
                f"""
                SELECT c.title, a.event_type, a.created_at AS updated_at
                FROM support_case_activity a
                JOIN support_cases c ON c.case_id = a.case_id
                WHERE {visibility.replace('created_by', 'c.created_by').replace('assigned_to', 'c.assigned_to')}
                ORDER BY a.created_at DESC, a.activity_id DESC
                LIMIT 5
                """,
                (actor_id, actor_id),
            ).fetchall()
        return {
            "case_count": int(row["case_count"]),
            "open_case_count": int(row["open_case_count"]),
            "pending_escalation_count": int(escalation_row["count"]),
            "active_referral_count": int(referral_row["count"]),
            "recent_activity": [
                {
                    "title": f"{item['title']} - {item['event_type'].replace('_', ' ')}",
                    "updated_at": item["updated_at"],
                }
                for item in recent
            ],
        }

    def get_case(self, case_id: str, actor_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = self._case_for_actor(connection, case_id, actor_id)
            result = dict(row)
            result["notes"] = [
                dict(item)
                for item in connection.execute(
                    "SELECT note_id, author_id, content, created_at "
                    "FROM support_case_notes WHERE case_id = ? "
                    "ORDER BY created_at, note_id",
                    (case_id,),
                ).fetchall()
            ]
            result["activity"] = [
                dict(item)
                for item in connection.execute(
                    "SELECT activity_id, actor_id, event_type, from_value, "
                    "to_value, created_at FROM support_case_activity "
                    "WHERE case_id = ? ORDER BY created_at, activity_id",
                    (case_id,),
                ).fetchall()
            ]
            result["assignments"] = [
                dict(item)
                for item in connection.execute(
                    "SELECT assignment_id, assigned_by, previous_assignee, "
                    "new_assignee, created_at FROM support_case_assignments "
                    "WHERE case_id = ? ORDER BY created_at, assignment_id",
                    (case_id,),
                ).fetchall()
            ]
            result["escalations"] = [
                dict(item)
                for item in connection.execute(
                    "SELECT escalation_id, recipient_id, status, created_by, "
                    "created_at, updated_at, resolved_at FROM "
                    "support_case_escalations WHERE case_id = ? "
                    "ORDER BY created_at DESC",
                    (case_id,),
                ).fetchall()
            ]
            result["referrals"] = [
                dict(item)
                for item in connection.execute(
                    "SELECT referral_id, category, status, created_at, updated_at "
                    "FROM fraud_referrals WHERE case_id = ? ORDER BY created_at DESC",
                    (case_id,),
                ).fetchall()
            ]
        return result

    def update_case(
        self,
        case_id: str,
        actor_id: str,
        *,
        updates: dict[str, str | None],
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        with self._transaction() as connection:
            existing = self._case_for_actor(connection, case_id, actor_id)
            fields = {
                key: value
                for key, value in updates.items()
                if key in {"title", "description", "category", "priority", "status"}
                and value is not None
            }
            if not fields:
                return dict(existing)
            old_status = existing["status"]
            new_status = fields.get("status", old_status)
            if new_status != old_status:
                allowed = {
                    "open": {"in_progress", "pending"},
                    "in_progress": {"pending", "resolved"},
                    "pending": {"in_progress", "resolved"},
                    "resolved": {"in_progress", "closed"},
                    "closed": set(),
                }
                if new_status not in allowed[old_status]:
                    raise OperationsConflictError(
                        f"Case status cannot transition from {old_status} to {new_status}."
                    )
                self._activity(
                    connection,
                    case_id=case_id,
                    actor_id=actor_id,
                    event_type="case_status_changed",
                    from_value=old_status,
                    to_value=new_status,
                    timestamp=now,
                )
            if "priority" in fields and fields["priority"] != existing["priority"]:
                self._activity(
                    connection,
                    case_id=case_id,
                    actor_id=actor_id,
                    event_type="case_priority_changed",
                    from_value=existing["priority"],
                    to_value=fields["priority"],
                    timestamp=now,
                )
            assignments = ", ".join(f"{key} = ?" for key in fields)
            values = list(fields.values())
            resolved_at = existing["resolved_at"]
            if new_status == "resolved":
                resolved_at = now
            elif new_status == "in_progress":
                resolved_at = None
            connection.execute(
                f"UPDATE support_cases SET {assignments}, updated_at = ?, "
                "resolved_at = ? WHERE case_id = ?",
                (*values, now, resolved_at, case_id),
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action="case_updated",
                resource_type="support_case",
                resource_id=case_id,
                timestamp=now,
                metadata={
                    "changed_fields": sorted(fields),
                    "status_from": old_status if new_status != old_status else None,
                    "status_to": new_status if new_status != old_status else None,
                },
            )
            updated = connection.execute(
                "SELECT * FROM support_cases WHERE case_id = ?", (case_id,)
            ).fetchone()
        return dict(updated)

    def assign_case(
        self,
        case_id: str,
        actor_id: str,
        assignee_id: str | None,
        *,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        with self._transaction() as connection:
            existing = self._case_for_actor(connection, case_id, actor_id)
            previous = existing["assigned_to"]
            if previous == assignee_id:
                raise OperationsConflictError("Case is already assigned to that employee.")
            connection.execute(
                "UPDATE support_cases SET assigned_to = ?, updated_at = ? "
                "WHERE case_id = ?",
                (assignee_id, now, case_id),
            )
            connection.execute(
                """
                INSERT INTO support_case_assignments (
                    assignment_id, case_id, assigned_by, previous_assignee,
                    new_assignee, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), case_id, actor_id, previous, assignee_id, now),
            )
            self._activity(
                connection,
                case_id=case_id,
                actor_id=actor_id,
                event_type="case_assignment_changed",
                from_value=previous,
                to_value=assignee_id,
                timestamp=now,
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action="case_assignment_changed",
                resource_type="support_case",
                resource_id=case_id,
                timestamp=now,
            )
            row = connection.execute(
                "SELECT * FROM support_cases WHERE case_id = ?", (case_id,)
            ).fetchone()
        return dict(row)

    def add_note(
        self,
        case_id: str,
        actor_id: str,
        content: str,
        *,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        note_id = str(uuid.uuid4())
        with self._transaction() as connection:
            self._case_for_actor(connection, case_id, actor_id)
            connection.execute(
                "INSERT INTO support_case_notes "
                "(note_id, case_id, author_id, content, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (note_id, case_id, actor_id, content, now),
            )
            connection.execute(
                "UPDATE support_cases SET updated_at = ? WHERE case_id = ?",
                (now, case_id),
            )
            self._activity(
                connection,
                case_id=case_id,
                actor_id=actor_id,
                event_type="internal_note_added",
                timestamp=now,
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action="internal_note_added",
                resource_type="support_case",
                resource_id=case_id,
                timestamp=now,
            )
        return {
            "note_id": note_id,
            "case_id": case_id,
            "author_id": actor_id,
            "content": content,
            "created_at": now,
        }

    def create_escalation(
        self,
        case_id: str,
        actor_id: str,
        reason: str,
        recipient_id: str,
        *,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        escalation_id = str(uuid.uuid4())
        with self._transaction() as connection:
            self._case_for_actor(connection, case_id, actor_id)
            case = connection.execute(
                "SELECT status FROM support_cases WHERE case_id = ?", (case_id,)
            ).fetchone()
            if case["status"] in {"resolved", "closed"}:
                raise OperationsConflictError(
                    "Resolved or closed cases cannot be escalated."
                )
            connection.execute(
                """
                INSERT INTO support_case_escalations (
                    escalation_id, case_id, reason, recipient_id, status,
                    created_by, created_at, updated_at, resolved_at
                ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, NULL)
                """,
                (escalation_id, case_id, reason, recipient_id, actor_id, now, now),
            )
            self._touch_case(connection, case_id, now)
            self._activity(
                connection,
                case_id=case_id,
                actor_id=actor_id,
                event_type="case_escalated",
                to_value=recipient_id,
                timestamp=now,
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action="escalation_created",
                resource_type="support_escalation",
                resource_id=escalation_id,
                timestamp=now,
            )
            row = connection.execute(
                "SELECT escalation_id, case_id, recipient_id, status, created_by, "
                "created_at, updated_at, resolved_at FROM support_case_escalations "
                "WHERE escalation_id = ?",
                (escalation_id,),
            ).fetchone()
        return dict(row)

    def transition_escalation(
        self,
        escalation_id: str,
        actor_id: str,
        recipient_id: str,
        target_status: str,
        *,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM support_case_escalations "
                "WHERE escalation_id = ? AND recipient_id = ?",
                (escalation_id, recipient_id),
            ).fetchone()
            if row is None:
                raise OperationsNotFoundError(escalation_id)
            allowed = {
                "pending": {"acknowledged"},
                "acknowledged": {"resolved"},
                "resolved": set(),
            }
            if target_status not in allowed[row["status"]]:
                raise OperationsConflictError(
                    f"Escalation cannot transition from {row['status']} to {target_status}."
                )
            resolved_at = now if target_status == "resolved" else None
            connection.execute(
                "UPDATE support_case_escalations SET status = ?, updated_at = ?, "
                "resolved_at = ? WHERE escalation_id = ?",
                (target_status, now, resolved_at, escalation_id),
            )
            self._touch_case(connection, row["case_id"], now)
            self._activity(
                connection,
                case_id=row["case_id"],
                actor_id=actor_id,
                event_type=f"escalation_{target_status}",
                from_value=row["status"],
                to_value=target_status,
                timestamp=now,
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action=f"escalation_{target_status}",
                resource_type="support_escalation",
                resource_id=escalation_id,
                timestamp=now,
            )
            updated = connection.execute(
                "SELECT escalation_id, case_id, recipient_id, status, created_by, "
                "created_at, updated_at, resolved_at FROM support_case_escalations "
                "WHERE escalation_id = ?",
                (escalation_id,),
            ).fetchone()
        return dict(updated)

    def create_referral(
        self,
        case_id: str,
        actor_id: str,
        *,
        reason: str,
        category: str,
        contextual_summary: str,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        referral_id = str(uuid.uuid4())
        with self._transaction() as connection:
            case = self._case_for_actor(connection, case_id, actor_id)
            if case["status"] in {"resolved", "closed"}:
                raise OperationsConflictError(
                    "Resolved or closed cases are not eligible for referral."
                )
            connection.execute(
                """
                INSERT INTO fraud_referrals (
                    referral_id, case_id, reason, category, contextual_summary,
                    created_by, created_at, status, assigned_investigator,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'submitted', NULL, ?)
                """,
                (
                    referral_id, case_id, reason, category, contextual_summary,
                    actor_id, now, now,
                ),
            )
            self._touch_case(connection, case_id, now)
            self._referral_event(
                connection,
                referral_id=referral_id,
                actor_id=actor_id,
                event_type="submitted",
                from_status=None,
                to_status="submitted",
                message=None,
                timestamp=now,
            )
            self._activity(
                connection,
                case_id=case_id,
                actor_id=actor_id,
                event_type="fraud_referral_submitted",
                to_value=referral_id,
                timestamp=now,
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action="referral_submitted",
                resource_type="fraud_referral",
                resource_id=referral_id,
                timestamp=now,
                metadata={"case_id": case_id, "category": category},
            )
            row = connection.execute(
                "SELECT referral_id, case_id, reason, category, contextual_summary, "
                "created_by, created_at, status, assigned_investigator, updated_at "
                "FROM fraud_referrals WHERE referral_id = ?",
                (referral_id,),
            ).fetchone()
        return dict(row)

    @staticmethod
    def _referral_event(
        connection: sqlite3.Connection,
        *,
        referral_id: str,
        actor_id: str,
        event_type: str,
        from_status: str | None,
        to_status: str | None,
        message: str | None,
        timestamp: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO support_referral_events (
                event_id, referral_id, actor_id, event_type, from_status,
                to_status, message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()), referral_id, actor_id, event_type,
                from_status, to_status, message, timestamp,
            ),
        )

    def list_referrals_for_case(
        self,
        case_id: str,
        actor_id: str,
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            self._case_for_actor(connection, case_id, actor_id)
            rows = connection.execute(
                "SELECT referral_id, case_id, reason, category, created_by, "
                "created_at, status, assigned_investigator, updated_at, "
                "(SELECT message FROM support_referral_events e "
                "WHERE e.referral_id = fraud_referrals.referral_id "
                "AND e.event_type = 'request_information' "
                "ORDER BY e.created_at DESC, e.event_id DESC LIMIT 1) "
                "AS latest_information_request "
                "FROM fraud_referrals WHERE case_id = ? ORDER BY created_at DESC",
                (case_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def respond_to_referral(
        self,
        referral_id: str,
        actor_id: str,
        response: str,
        *,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        with self._transaction() as connection:
            row = connection.execute(
                """
                SELECT r.* FROM fraud_referrals r
                JOIN support_cases c ON c.case_id = r.case_id
                WHERE r.referral_id = ? AND r.status = 'more_information_requested'
                  AND (c.created_by = ? OR c.assigned_to = ?)
                """,
                (referral_id, actor_id, actor_id),
            ).fetchone()
            if row is None:
                raise OperationsNotFoundError(referral_id)
            connection.execute(
                "UPDATE fraud_referrals SET status = 'under_review', updated_at = ? "
                "WHERE referral_id = ?",
                (now, referral_id),
            )
            self._touch_case(connection, row["case_id"], now)
            self._referral_event(
                connection,
                referral_id=referral_id,
                actor_id=actor_id,
                event_type="support_response",
                from_status="more_information_requested",
                to_status="under_review",
                message=response,
                timestamp=now,
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action="referral_information_provided",
                resource_type="fraud_referral",
                resource_id=referral_id,
                timestamp=now,
            )
            updated = connection.execute(
                "SELECT referral_id, case_id, reason, category, created_by, "
                "created_at, status, assigned_investigator, updated_at "
                "FROM fraud_referrals WHERE referral_id = ?",
                (referral_id,),
            ).fetchone()
        return dict(updated)

    def list_investigator_referrals(
        self,
        actor_id: str,
        *,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["((assigned_investigator IS NULL AND status = 'submitted') "
                   "OR assigned_investigator = ?)"]
        values: list[Any] = [actor_id]
        if status:
            clauses.append("status = ?")
            values.append(status)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT referral_id, case_id, reason, category, contextual_summary, "
                "created_by, created_at, status, assigned_investigator, updated_at "
                "FROM fraud_referrals WHERE "
                + " AND ".join(clauses)
                + " ORDER BY created_at DESC, referral_id",
                values,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_investigator_referral(
        self,
        referral_id: str,
        actor_id: str,
    ) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT referral_id, case_id, reason, category, contextual_summary, "
                "created_by, created_at, status, assigned_investigator, updated_at "
                "FROM fraud_referrals WHERE referral_id = ? AND "
                "((assigned_investigator IS NULL AND status = 'submitted') "
                "OR assigned_investigator = ?)",
                (referral_id, actor_id),
            ).fetchone()
            if row is None:
                raise OperationsNotFoundError(referral_id)
            result = dict(row)
            result["history"] = [
                dict(event)
                for event in connection.execute(
                    "SELECT event_id, actor_id, event_type, from_status, to_status, message, "
                    "created_at FROM support_referral_events "
                    "WHERE referral_id = ? ORDER BY created_at, event_id",
                    (referral_id,),
                ).fetchall()
            ]
        return result

    def transition_referral(
        self,
        referral_id: str,
        actor_id: str,
        *,
        event_type: str,
        target_status: str,
        message: str | None = None,
        investigator_id: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        now = timestamp or self._now()
        transitions = {
            "submitted": {
                "start_review": "under_review",
                "accept": "accepted",
                "reject": "rejected",
                "request_information": "more_information_requested",
            },
            "under_review": {
                "accept": "accepted",
                "reject": "rejected",
                "request_information": "more_information_requested",
            },
            "accepted": {
                "request_information": "more_information_requested",
                "complete": "completed",
                "assign": "accepted",
            },
            "more_information_requested": {},
            "rejected": {},
            "completed": {},
        }
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM fraud_referrals WHERE referral_id = ? AND "
                "((assigned_investigator IS NULL AND status = 'submitted') "
                "OR assigned_investigator = ?)",
                (referral_id, actor_id),
            ).fetchone()
            if row is None:
                raise OperationsNotFoundError(referral_id)
            next_status = transitions[row["status"]].get(event_type)
            if next_status is None or next_status != target_status:
                raise OperationsConflictError(
                    f"Referral cannot transition from {row['status']} using {event_type}."
                )
            assigned = investigator_id or actor_id or row["assigned_investigator"]
            connection.execute(
                "UPDATE fraud_referrals SET status = ?, assigned_investigator = ?, "
                "updated_at = ? WHERE referral_id = ?",
                (next_status, assigned, now, referral_id),
            )
            self._touch_case(connection, row["case_id"], now)
            self._referral_event(
                connection,
                referral_id=referral_id,
                actor_id=actor_id,
                event_type=event_type,
                from_status=row["status"],
                to_status=next_status,
                message=message,
                timestamp=now,
            )
            self._audit(
                connection,
                actor_id=actor_id,
                action=f"referral_{event_type}",
                resource_type="fraud_referral",
                resource_id=referral_id,
                timestamp=now,
                metadata={"status_from": row["status"], "status_to": next_status},
            )
            updated = connection.execute(
                "SELECT referral_id, case_id, reason, category, contextual_summary, "
                "created_by, created_at, status, assigned_investigator, updated_at "
                "FROM fraud_referrals WHERE referral_id = ?",
                (referral_id,),
            ).fetchone()
        return dict(updated)

    def list_audit_events(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM support_operations_audit "
                "ORDER BY timestamp DESC, audit_id LIMIT ?",
                (max(1, min(limit, 500)),),
            ).fetchall()
        results = []
        for row in rows:
            record = dict(row)
            record["metadata"] = json.loads(record.pop("metadata_json"))
            results.append(record)
        return results

    def record_audit(
        self,
        *,
        actor_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        outcome: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._transaction() as connection:
            self._audit(
                connection,
                actor_id=actor_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                timestamp=self._now(),
                outcome=outcome,
                metadata=metadata,
            )

    def get_escalation(self, escalation_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT escalation_id, case_id, recipient_id, status, created_by, "
                "created_at, updated_at, resolved_at FROM support_case_escalations "
                "WHERE escalation_id = ?",
                (escalation_id,),
            ).fetchone()
        if row is None:
            raise OperationsNotFoundError(escalation_id)
        return dict(row)
