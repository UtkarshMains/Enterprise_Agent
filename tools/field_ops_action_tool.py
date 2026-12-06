import json
import secrets
import uuid
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from functools import wraps
from typing import Any, Callable, Generator, Literal, Optional, TypeVar, cast

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import Connection

from db import CloudPostgresClient

JOURNAL_DDL = """
CREATE TABLE IF NOT EXISTS field_ops_action_journal (
    created_order BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
    action_id TEXT PRIMARY KEY,
    confirmation_code TEXT NOT NULL UNIQUE,
    action_type TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    before_state JSONB,
    after_state JSONB,
    status TEXT NOT NULL CHECK (
        status IN ('PENDING', 'APPLIED', 'ROLLED_BACK', 'CANCELLED', 'EXPIRED')
    ),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (
        CURRENT_TIMESTAMP + INTERVAL '10 minutes'
    ),
    applied_at TIMESTAMPTZ,
    rolled_back_at TIMESTAMPTZ
)
"""

PRIORITY_VALUES = {
    "P1": "1 - Critical",
    "CRITICAL": "1 - Critical",
    "P2": "2 - High",
    "HIGH": "2 - High",
    "P3": "3 - Moderate",
    "MODERATE": "3 - Moderate",
}
ActionTool = TypeVar("ActionTool", bound=Callable[..., dict[str, Any]])


def _report_action_errors(function: ActionTool) -> ActionTool:
    @wraps(function)
    def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return function(*args, **kwargs)
        except (ValueError, RuntimeError, SQLAlchemyError) as error:
            return {"status": "error", "message": str(error)}

    return cast(ActionTool, wrapped)


@contextmanager
def _transaction() -> Generator[Connection, None, None]:
    db = CloudPostgresClient()
    try:
        db.connect()
        if db.engine is None:
            raise RuntimeError("Database connection was not initialized.")
        with db.engine.begin() as connection:
            connection.execute(text(JOURNAL_DDL))
            yield connection
    finally:
        db.close()


def _fetch_one(
    connection: Connection,
    query: str,
    params: dict[str, Any],
    not_found_message: str,
) -> dict[str, Any]:
    row = connection.execute(text(query), params).mappings().first()
    if row is None:
        raise ValueError(not_found_message)
    return dict(row)


def _prepare_action(
    connection: Connection,
    *,
    action_type: str,
    entity_type: str,
    entity_id: str,
    payload: dict[str, Any],
    before_state: Optional[dict[str, Any]],
    summary: str,
) -> dict[str, Any]:
    for _ in range(10):
        action_id = str(uuid.uuid4())
        confirmation_code = f"{secrets.randbelow(1_000_000):06d}"
        inserted = connection.execute(
            text(
                """
                INSERT INTO field_ops_action_journal (
                    action_id, confirmation_code, action_type, entity_type,
                    entity_id, payload, before_state, status
                )
                VALUES (
                    :action_id, :confirmation_code, :action_type, :entity_type,
                    :entity_id, CAST(:payload AS JSONB),
                    CAST(:before_state AS JSONB), 'PENDING'
                )
                ON CONFLICT (confirmation_code) DO NOTHING
                RETURNING action_id
                """
            ),
            {
                "action_id": action_id,
                "confirmation_code": confirmation_code,
                "action_type": action_type,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "payload": json.dumps(payload),
                "before_state": (
                    json.dumps(before_state) if before_state is not None else None
                ),
            },
        ).first()
        if inserted is not None:
            return {
                "status": "confirmation_required",
                "action_id": action_id,
                "confirmation_code": confirmation_code,
                "summary": summary,
                "expires_in_minutes": 10,
                "message": (
                    f"No operational records were changed. To commit, say "
                    f"'confirm action {confirmation_code}'."
                ),
            }
    raise RuntimeError("Could not allocate a unique action confirmation code.")


@_report_action_errors
def prepare_linked_incident_and_jira(
    cmdb_ci: str,
    incident_summary: Optional[str] = None,
    jira_summary: Optional[str] = None,
    assignment_group: Optional[str] = None,
) -> dict[str, Any]:
    """Prepare a P2 incident and linked memory-leak Jira bug for confirmation.

    The demo IDs are reserved as INC-88412 and INFRA-309. This tool only stages
    the requested action; use the returned confirmation code to commit it.
    """
    cmdb_ci = cmdb_ci.strip()
    if not cmdb_ci:
        raise ValueError("cmdb_ci is required.")
    incident_summary = (incident_summary or f"P2 incident for {cmdb_ci}").strip()
    jira_summary = (jira_summary or f"Memory-leak bug on {cmdb_ci}").strip()
    if not incident_summary or not jira_summary:
        raise ValueError("incident_summary and jira_summary cannot be empty.")

    with _transaction() as connection:
        asset = _fetch_one(
            connection,
            """
            SELECT name, rack_id, assignment_group
            FROM servicenow_cmdb
            WHERE name = :cmdb_ci
            FOR UPDATE
            """,
            {"cmdb_ci": cmdb_ci},
            f"No CMDB asset found for {cmdb_ci}.",
        )
        resolved_group = assignment_group.strip() if assignment_group else asset["assignment_group"]
        if not resolved_group:
            raise ValueError("No assignment group is available for this CMDB asset.")

        incident_exists = connection.execute(
            text("SELECT 1 FROM servicenow_incidents WHERE number = :number"),
            {"number": "INC-88412"},
        ).first()
        jira_exists = connection.execute(
            text('SELECT 1 FROM jira_hardware_issues WHERE "key" = :jira_key'),
            {"jira_key": "INFRA-309"},
        ).first()
        if incident_exists or jira_exists:
            raise ValueError(
                "INC-88412 or INFRA-309 already exists; refusing to overwrite demo records."
            )

        payload = {
            "incident": {
                "sys_id": str(uuid.uuid4()),
                "number": "INC-88412",
                "short_description": incident_summary,
                "cmdb_ci": cmdb_ci,
                "rack_id": asset["rack_id"],
                "priority": PRIORITY_VALUES["P2"],
                "state": "1 - New",
                "assignment_group": resolved_group,
                "linked_jira": "INFRA-309",
            },
            "jira": {
                "key": "INFRA-309",
                "project": "INFRA",
                "issuetype": "Bug",
                "summary": jira_summary,
                "priority": "High",
                "status": "Open",
                "assignee": None,
                "labels": json.dumps(["memory-leak", cmdb_ci]),
                "servicenow_ref": "INC-88412",
            },
        }
        return _prepare_action(
            connection,
            action_type="create_linked_incident_and_jira",
            entity_type="incident",
            entity_id="INC-88412",
            payload=payload,
            before_state={"incident": None, "jira": None},
            summary="Create P2 incident INC-88412 and linked Jira bug INFRA-309.",
        )


@_report_action_errors
def prepare_incident_priority_update(
    incident_number: str,
    note: str,
    priority: Literal["P1", "P2", "P3", "Critical", "High", "Moderate"] = "P2",
) -> dict[str, Any]:
    """Prepare a priority change and note append to a ServiceNow incident."""
    incident_number = incident_number.strip()
    note = note.strip()
    if not incident_number or not note:
        raise ValueError("incident_number and note are required.")

    with _transaction() as connection:
        incident = _fetch_one(
            connection,
            """
            SELECT number, priority, close_notes
            FROM servicenow_incidents
            WHERE number = :number
            FOR UPDATE
            """,
            {"number": incident_number},
            f"Incident {incident_number} was not found.",
        )
        old_notes = incident["close_notes"] or ""
        appended_notes = f"{old_notes.rstrip()}\n[Voice update] {note}".strip()
        priority_value = PRIORITY_VALUES.get(priority.strip().upper())
        if priority_value is None:
            raise ValueError("priority must be P1/Critical, P2/High, or P3/Moderate.")
        payload = {
            "priority": priority_value,
            "close_notes": appended_notes,
        }
        return _prepare_action(
            connection,
            action_type="update_incident",
            entity_type="incident",
            entity_id=incident_number,
            payload=payload,
            before_state={
                "priority": incident["priority"],
                "close_notes": incident["close_notes"],
            },
            summary=f"Set {incident_number} to {payload['priority']} and append the supplied note.",
        )


@_report_action_errors
def prepare_work_order_reservation(
    work_order_number: str,
    cmdb_ci: str,
    assigned_to: str,
    part_keyword: str = "SFP",
    quantity: int = 1,
) -> dict[str, Any]:
    """Prepare a work-order assignment and spare-part reservation for confirmation."""
    work_order_number = work_order_number.strip()
    cmdb_ci = cmdb_ci.strip()
    assigned_to = assigned_to.strip()
    part_keyword = part_keyword.strip()
    if not all((work_order_number, cmdb_ci, assigned_to, part_keyword)):
        raise ValueError(
            "work_order_number, cmdb_ci, assigned_to, and part_keyword are required."
        )
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValueError("quantity must be a positive integer.")

    with _transaction() as connection:
        work_order = _fetch_one(
            connection,
            """
            SELECT number, cmdb_ci, state, assigned_to, required_part_sku,
                   short_description, part_stock_available
            FROM servicenow_work_orders
            WHERE number = :number AND cmdb_ci = :cmdb_ci
            FOR UPDATE
            """,
            {"number": work_order_number, "cmdb_ci": cmdb_ci},
            f"Work order {work_order_number} was not found for {cmdb_ci}.",
        )
        if work_order["state"] not in {
            "Ready for Work",
            "Assigned",
            "Work In Progress",
        }:
            raise ValueError(
                f"Work order {work_order_number} cannot reserve parts from state "
                f"{work_order['state']!r}."
            )
        part_text = " ".join(
            str(work_order.get(field) or "")
            for field in ("required_part_sku", "short_description")
        )
        if part_keyword.casefold() not in part_text.casefold():
            raise ValueError(
                f"Work order {work_order_number} does not match part '{part_keyword}'."
            )
        try:
            stock = Decimal(str(work_order["part_stock_available"]))
        except (InvalidOperation, TypeError):
            raise ValueError(
                f"Work order {work_order_number} has invalid part-stock data."
            ) from None
        if not stock.is_finite() or stock != stock.to_integral_value():
            raise ValueError("Part stock must be a finite whole-number count.")
        if stock < quantity:
            raise ValueError(
                f"Insufficient stock: {stock} available, {quantity} requested."
            )

        payload = {
            "assigned_to": assigned_to,
            "state": "Work In Progress",
            "part_stock_available": str(int(stock) - quantity),
        }
        before_state = {
            "cmdb_ci": work_order["cmdb_ci"],
            "assigned_to": work_order["assigned_to"],
            "state": work_order["state"],
            "part_stock_available": str(work_order["part_stock_available"]),
        }
        return _prepare_action(
            connection,
            action_type="reserve_work_order_part",
            entity_type="work_order",
            entity_id=work_order_number,
            payload={
                **payload,
                "cmdb_ci": cmdb_ci,
                "part_keyword": part_keyword,
                "quantity": quantity,
            },
            before_state=before_state,
            summary=(
                f"Assign {work_order_number} to {assigned_to}, set it to Work In Progress, "
                f"and reserve {quantity} {part_keyword} part(s)."
            ),
        )


@_report_action_errors
def prepare_close_work_order(
    work_order_number: str,
    cmdb_ci: str,
) -> dict[str, Any]:
    """Prepare closing a completed work order."""
    work_order_number = work_order_number.strip()
    cmdb_ci = cmdb_ci.strip()
    if not work_order_number or not cmdb_ci:
        raise ValueError("work_order_number and cmdb_ci are required.")

    with _transaction() as connection:
        work_order = _fetch_one(
            connection,
            """
            SELECT number, cmdb_ci, state
            FROM servicenow_work_orders
            WHERE number = :number AND cmdb_ci = :cmdb_ci
            FOR UPDATE
            """,
            {"number": work_order_number, "cmdb_ci": cmdb_ci},
            f"Work order {work_order_number} was not found for {cmdb_ci}.",
        )
        if work_order["state"] not in {"Assigned", "Work In Progress"}:
            raise ValueError(
                f"Work order {work_order_number} cannot be closed from state "
                f"{work_order['state']!r}."
            )
        return _prepare_action(
            connection,
            action_type="close_work_order",
            entity_type="work_order",
            entity_id=work_order_number,
            payload={"cmdb_ci": cmdb_ci, "state": "Closed Complete"},
            before_state={"state": work_order["state"]},
            summary=f"Close work order {work_order_number} as Closed Complete.",
        )


@_report_action_errors
def prepare_alert_acknowledgement(
    problem_id: str,
    rack_id: str,
) -> dict[str, Any]:
    """Prepare acknowledging an open Dynatrace alert for confirmation."""
    problem_id = problem_id.strip()
    rack_id = rack_id.strip()
    if not problem_id or not rack_id:
        raise ValueError("problem_id and rack_id are required.")

    with _transaction() as connection:
        alert = _fetch_one(
            connection,
            """
            SELECT problem_id, rack, status
            FROM dynatrace_alerts_metrics
            WHERE problem_id = :problem_id
            FOR UPDATE
            """,
            {"problem_id": problem_id},
            f"Alert {problem_id} was not found.",
        )
        if alert["rack"] != rack_id:
            raise ValueError(
                f"Alert {problem_id} belongs to {alert['rack']!r}, not {rack_id!r}."
            )
        if alert["status"] != "OPEN":
            raise ValueError(
                f"Alert {problem_id} is {alert['status']!r}; only OPEN alerts can be acknowledged."
            )
        return _prepare_action(
            connection,
            action_type="acknowledge_alert",
            entity_type="alert",
            entity_id=problem_id,
            payload={"rack": rack_id, "status": "ACKNOWLEDGED"},
            before_state={"status": alert["status"]},
            summary=f"Acknowledge alert {problem_id} on {rack_id}.",
        )


@_report_action_errors
def prepare_rollback_latest_field_ops_action(
    entity_type: Literal["incident", "work_order", "alert"],
    entity_id: str,
) -> dict[str, Any]:
    """Prepare a rollback for the latest action on a specific record."""
    entity_id = entity_id.strip()
    if not entity_id:
        raise ValueError("entity_id is required to locate the action to roll back.")

    with _transaction() as connection:
        action = connection.execute(
            text(
                """
                SELECT action_id, action_type, status
                FROM field_ops_action_journal
                WHERE entity_type = :entity_type
                  AND entity_id = :entity_id
                  AND action_type <> 'rollback'
                  AND (
                      status = 'APPLIED'
                      OR (status = 'PENDING' AND expires_at > CURRENT_TIMESTAMP)
                  )
                ORDER BY created_order DESC
                LIMIT 1
                FOR UPDATE
                """
            ),
            {"entity_type": entity_type, "entity_id": entity_id},
        ).mappings().first()
        if action is None:
            raise ValueError(f"No recorded action exists for {entity_type} {entity_id}.")
        if action["status"] != "APPLIED":
            raise ValueError(
                f"The latest action for {entity_id} is {action['status'].lower()}, not applied."
            )
        return _prepare_action(
            connection,
            action_type="rollback",
            entity_type=entity_type,
            entity_id=entity_id,
            payload={"source_action_id": action["action_id"]},
            before_state=None,
            summary=f"Rollback the latest applied action for {entity_type} {entity_id}.",
        )


def _require_returned_row(result: Any, message: str) -> None:
    if result.first() is None:
        raise ValueError(message)


def _apply_action(
    connection: Connection,
    action_type: str,
    entity_id: str,
    payload: dict[str, Any],
    before_state: dict[str, Any],
) -> dict[str, Any]:
    if action_type == "create_linked_incident_and_jira":
        incident = payload["incident"]
        jira = payload["jira"]
        _require_returned_row(
            connection.execute(
                text(
                    """
                    INSERT INTO servicenow_incidents (
                        sys_id, number, short_description, cmdb_ci, rack_id,
                        priority, state, assignment_group, opened_at,
                        resolved_at, close_notes, linked_jira
                    )
                    VALUES (
                        :sys_id, :number, :short_description, :cmdb_ci, :rack_id,
                        :priority, :state, :assignment_group, CURRENT_TIMESTAMP,
                        NULL, NULL, :linked_jira
                    )
                    RETURNING number
                    """
                ),
                incident,
            ),
            "Could not create the ServiceNow incident.",
        )
        _require_returned_row(
            connection.execute(
                text(
                    """
                    INSERT INTO jira_hardware_issues (
                        "key", project, issuetype, summary, priority, status,
                        assignee, labels, servicenow_ref
                    )
                    VALUES (
                        :key, :project, :issuetype, :summary, :priority, :status,
                        :assignee, :labels, :servicenow_ref
                    )
                    RETURNING "key"
                    """
                ),
                jira,
            ),
            "Could not create the linked Jira issue.",
        )
        return {
            "incident_state": incident["state"],
            "jira_status": jira["status"],
        }

    if action_type == "update_incident":
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE servicenow_incidents
                    SET priority = :priority, close_notes = :close_notes
                    WHERE number = :number
                      AND priority IS NOT DISTINCT FROM :before_priority
                      AND close_notes IS NOT DISTINCT FROM :before_close_notes
                    RETURNING number
                    """
                ),
                {
                    "number": entity_id,
                    **payload,
                    "before_priority": before_state["priority"],
                    "before_close_notes": before_state["close_notes"],
                },
            ),
            "Incident changed after preview; no update was committed.",
        )
        return payload

    if action_type == "reserve_work_order_part":
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE servicenow_work_orders
                    SET assigned_to = :assigned_to,
                        state = :state,
                        part_stock_available = :stock_after
                    WHERE number = :number
                      AND cmdb_ci = :cmdb_ci
                      AND assigned_to IS NOT DISTINCT FROM :before_assigned_to
                      AND state IS NOT DISTINCT FROM :before_state
                      AND part_stock_available::text IS NOT DISTINCT FROM :before_stock
                    RETURNING number
                    """
                ),
                {
                    "number": entity_id,
                    "cmdb_ci": payload["cmdb_ci"],
                    "assigned_to": payload["assigned_to"],
                    "state": payload["state"],
                    "stock_after": payload["part_stock_available"],
                    "before_assigned_to": before_state["assigned_to"],
                    "before_state": before_state["state"],
                    "before_stock": str(before_state["part_stock_available"]),
                },
            ),
            "Work order changed after preview; no reservation was committed.",
        )
        return {
            "assigned_to": payload["assigned_to"],
            "state": payload["state"],
            "part_stock_available": payload["part_stock_available"],
        }

    if action_type == "close_work_order":
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE servicenow_work_orders
                    SET state = :state
                    WHERE number = :number
                      AND cmdb_ci = :cmdb_ci
                      AND state IS NOT DISTINCT FROM :before_state
                    RETURNING number
                    """
                ),
                {
                    "number": entity_id,
                    "cmdb_ci": payload["cmdb_ci"],
                    "state": payload["state"],
                    "before_state": before_state["state"],
                },
            ),
            "Work order changed after preview; it was not closed.",
        )
        return {"state": payload["state"]}

    if action_type == "acknowledge_alert":
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE dynatrace_alerts_metrics
                    SET status = :status
                    WHERE problem_id = :problem_id
                      AND rack = :rack
                      AND status IS NOT DISTINCT FROM :before_status
                    RETURNING problem_id
                    """
                ),
                {
                    "problem_id": entity_id,
                    "rack": payload["rack"],
                    "status": payload["status"],
                    "before_status": before_state["status"],
                },
            ),
            "Alert changed after preview; it was not acknowledged.",
        )
        return {"status": payload["status"]}

    raise ValueError(f"Unknown pending action type: {action_type}.")


def _perform_rollback(
    connection: Connection,
    action: dict[str, Any],
) -> dict[str, Any]:
    action_type = action["action_type"]
    entity_id = action["entity_id"]
    payload = action["payload"]
    before_state = action["before_state"]
    after_state = action["after_state"]

    if action_type == "create_linked_incident_and_jira":
        incident_number = payload["incident"]["number"]
        jira_key = payload["jira"]["key"]
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE jira_hardware_issues
                    SET status = 'Cancelled'
                    WHERE "key" = :jira_key
                      AND status IS NOT DISTINCT FROM :after_status
                      AND servicenow_ref = :incident_number
                    RETURNING "key"
                    """
                ),
                {
                    "jira_key": jira_key,
                    "after_status": after_state["jira_status"],
                    "incident_number": incident_number,
                },
            ),
            "Linked Jira issue changed after creation; rollback stopped.",
        )
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE servicenow_incidents
                    SET state = '8 - Cancelled'
                    WHERE number = :incident_number
                      AND state IS NOT DISTINCT FROM :after_state
                      AND linked_jira = :jira_key
                    RETURNING number
                    """
                ),
                {
                    "incident_number": incident_number,
                    "after_state": after_state["incident_state"],
                    "jira_key": jira_key,
                },
            ),
            "Linked incident changed after creation; rollback stopped.",
        )
        return {"incident_state": "8 - Cancelled", "jira_status": "Cancelled"}

    if action_type == "update_incident":
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE servicenow_incidents
                    SET priority = :before_priority, close_notes = :before_close_notes
                    WHERE number = :number
                      AND priority IS NOT DISTINCT FROM :after_priority
                      AND close_notes IS NOT DISTINCT FROM :after_close_notes
                    RETURNING number
                    """
                ),
                {
                    "number": entity_id,
                    "before_priority": before_state["priority"],
                    "before_close_notes": before_state["close_notes"],
                    "after_priority": after_state["priority"],
                    "after_close_notes": after_state["close_notes"],
                },
            ),
            "Incident changed after the action; rollback stopped to preserve newer edits.",
        )
        return before_state

    if action_type == "reserve_work_order_part":
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE servicenow_work_orders
                    SET assigned_to = :before_assigned_to,
                        state = :before_state,
                        part_stock_available = :before_stock
                    WHERE number = :number
                      AND cmdb_ci = :cmdb_ci
                      AND assigned_to IS NOT DISTINCT FROM :after_assigned_to
                      AND state IS NOT DISTINCT FROM :after_state
                      AND part_stock_available::text IS NOT DISTINCT FROM :after_stock
                    RETURNING number
                    """
                ),
                {
                    "number": entity_id,
                    "cmdb_ci": before_state["cmdb_ci"],
                    "before_assigned_to": before_state["assigned_to"],
                    "before_state": before_state["state"],
                    "before_stock": str(before_state["part_stock_available"]),
                    "after_assigned_to": after_state["assigned_to"],
                    "after_state": after_state["state"],
                    "after_stock": str(after_state["part_stock_available"]),
                },
            ),
            "Work order changed after the action; rollback stopped to preserve newer edits.",
        )
        return before_state

    if action_type == "close_work_order":
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE servicenow_work_orders
                    SET state = :before_state
                    WHERE number = :number
                      AND cmdb_ci = :cmdb_ci
                      AND state IS NOT DISTINCT FROM :after_state
                    RETURNING number
                    """
                ),
                {
                    "number": entity_id,
                    "cmdb_ci": action["payload"]["cmdb_ci"],
                    "before_state": before_state["state"],
                    "after_state": after_state["state"],
                },
            ),
            "Work order changed after the action; rollback stopped to preserve newer edits.",
        )
        return before_state

    if action_type == "acknowledge_alert":
        _require_returned_row(
            connection.execute(
                text(
                    """
                    UPDATE dynatrace_alerts_metrics
                    SET status = :before_status
                    WHERE problem_id = :problem_id
                      AND rack = :rack
                      AND status IS NOT DISTINCT FROM :after_status
                    RETURNING problem_id
                    """
                ),
                {
                    "problem_id": entity_id,
                    "rack": payload["rack"],
                    "before_status": before_state["status"],
                    "after_status": after_state["status"],
                },
            ),
            "Alert changed after the action; rollback stopped to preserve newer status.",
        )
        return before_state

    raise ValueError(f"Action type {action_type!r} cannot be rolled back.")


@_report_action_errors
def confirm_field_ops_action(confirmation_code: str) -> dict[str, Any]:
    """Commit a prepared operation only when its six-digit code is explicitly given."""
    confirmation_code = confirmation_code.strip()
    if len(confirmation_code) != 6 or not confirmation_code.isdigit():
        raise ValueError("Speak the six-digit confirmation code returned by the prepare tool.")

    with _transaction() as connection:
        pending = connection.execute(
            text(
                """
                SELECT *, expires_at > CURRENT_TIMESTAMP AS is_active
                FROM field_ops_action_journal
                WHERE confirmation_code = :confirmation_code
                FOR UPDATE
                """
            ),
            {"confirmation_code": confirmation_code},
        ).mappings().first()
        if pending is None:
            raise ValueError("No prepared action exists for that confirmation code.")
        if pending["status"] != "PENDING":
            raise ValueError(
                f"That action is {pending['status'].lower()} and cannot be confirmed."
            )
        if not pending["is_active"]:
            connection.execute(
                text(
                    """
                    UPDATE field_ops_action_journal
                    SET status = 'EXPIRED'
                    WHERE action_id = :action_id
                    """
                ),
                {"action_id": pending["action_id"]},
            )
            return {"status": "error", "message": "The confirmation code has expired."}

        action = dict(pending)
        if action["action_type"] == "rollback":
            source = _fetch_one(
                connection,
                """
                SELECT *
                FROM field_ops_action_journal
                WHERE action_id = :action_id
                FOR UPDATE
                """,
                {"action_id": action["payload"]["source_action_id"]},
                "The action selected for rollback no longer exists.",
            )
            if source["status"] != "APPLIED":
                raise ValueError("The selected action is no longer applied.")
            restored_state = _perform_rollback(connection, source)
            connection.execute(
                text(
                    """
                    UPDATE field_ops_action_journal
                    SET status = 'ROLLED_BACK', rolled_back_at = CURRENT_TIMESTAMP
                    WHERE action_id = :action_id AND status = 'APPLIED'
                    """
                ),
                {"action_id": source["action_id"]},
            )
            applied_state = {"restored_state": restored_state}
            result_message = f"Rollback committed for {action['entity_id']}."
        else:
            applied_state = _apply_action(
                connection,
                action["action_type"],
                action["entity_id"],
                action["payload"],
                action["before_state"],
            )
            result_message = f"Action committed for {action['entity_id']}."

        connection.execute(
            text(
                """
                UPDATE field_ops_action_journal
                SET status = 'APPLIED',
                    after_state = CAST(:after_state AS JSONB),
                    applied_at = CURRENT_TIMESTAMP
                WHERE action_id = :action_id AND status = 'PENDING'
                """
            ),
            {
                "action_id": action["action_id"],
                "after_state": json.dumps(applied_state),
            },
        )

    return {
        "status": "applied",
        "action_id": action["action_id"],
        "entity_type": action["entity_type"],
        "entity_id": action["entity_id"],
        "result": result_message,
    }


@_report_action_errors
def cancel_pending_field_ops_action(confirmation_code: str) -> dict[str, Any]:
    """Cancel a prepared operation without changing operational records."""
    confirmation_code = confirmation_code.strip()
    if len(confirmation_code) != 6 or not confirmation_code.isdigit():
        raise ValueError("Speak the six-digit confirmation code returned by the prepare tool.")

    with _transaction() as connection:
        cancelled = connection.execute(
            text(
                """
                UPDATE field_ops_action_journal
                SET status = 'CANCELLED'
                WHERE confirmation_code = :confirmation_code
                  AND status = 'PENDING'
                  AND expires_at > CURRENT_TIMESTAMP
                RETURNING action_id, entity_type, entity_id
                """
            ),
            {"confirmation_code": confirmation_code},
        ).mappings().first()
        if cancelled is None:
            raise ValueError("No active pending action exists for that confirmation code.")
        return {"status": "cancelled", **dict(cancelled)}


