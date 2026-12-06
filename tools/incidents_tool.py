from typing import Any, Optional
from db import CloudPostgresClient


def lookup_servicenow_incidents(
    incident_number: Optional[str] = None,
    cmdb_ci: Optional[str] = None,
    rack_id: Optional[str] = None,
    state: Optional[str] = None,
    priority: Optional[str] = None,
    assignment_group: Optional[str] = None,
) -> dict[str, Any]:
    """
    Use this tool for live/open ServiceNow incidents and exact ticket lookups.
    Accepts any combination of filter parameters to query the servicenow_incidents ITSM tickets table.

    Args:
        incident_number: Direct ticket lookup (e.g., "INC-88405", "88405"). Maps to column 'number'.
        cmdb_ci: Configuration item / server name (e.g., "pay-db-04", "branch-rtr-pune-04"). Maps to column 'cmdb_ci'.
        rack_id: Rack identifier (e.g., "Rack 4B", "4B"). Maps to column 'rack_id'.
        state: Ticket state or alias ("open" maps to '1 - New'/'2 - In Progress'; "resolved" maps to '6 - Resolved'/'7 - Closed').
        priority: Priority level or alias ("P1" -> '1 - Critical', "P2" -> '2 - High', "P3" -> '3 - Moderate').
        assignment_group: Owning queue name (e.g., "Infra-DB", "DC-Facilities-Power"). Maps to column 'assignment_group'.
    """
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if incident_number and incident_number.strip():
        clean_num = incident_number.strip().replace(" ", "-")
        conditions.append("number ILIKE :incident_number")
        params["incident_number"] = f"%{clean_num}%"

    if cmdb_ci and cmdb_ci.strip():
        normalized_ci = cmdb_ci.strip().replace(" ", "").replace("-", "")
        conditions.append("REPLACE(REPLACE(cmdb_ci, '-', ''), ' ', '') ILIKE :cmdb_ci")
        params["cmdb_ci"] = f"%{normalized_ci}%"

    if rack_id and rack_id.strip():
        normalized_rack = rack_id.strip().replace(" ", "").replace("-", "")
        conditions.append("REPLACE(REPLACE(rack_id, '-', ''), ' ', '') ILIKE :rack_id")
        params["rack_id"] = f"%{normalized_rack}%"

    if state and state.strip():
        state_clean = state.strip().lower()
        if state_clean in {"open", "active", "unresolved"}:
            conditions.append("state IN ('1 - New', '2 - In Progress')")
        elif state_clean in {"resolved", "closed", "done"}:
            conditions.append("state IN ('6 - Resolved', '7 - Closed')")
        else:
            conditions.append("state ILIKE :state")
            params["state"] = f"%{state.strip()}%"

    if priority and priority.strip():
        prio_clean = priority.strip().upper()
        priority_map = {
            "P1": "1 - Critical",
            "1": "1 - Critical",
            "CRITICAL": "1 - Critical",
            "P2": "2 - High",
            "2": "2 - High",
            "HIGH": "2 - High",
            "P3": "3 - Moderate",
            "3": "3 - Moderate",
            "MODERATE": "3 - Moderate",
        }
        if prio_clean in priority_map:
            conditions.append("priority = :priority")
            params["priority"] = priority_map[prio_clean]
        else:
            conditions.append("priority ILIKE :priority")
            params["priority"] = f"%{priority.strip()}%"

    if assignment_group and assignment_group.strip():
        conditions.append("assignment_group ILIKE :assignment_group")
        params["assignment_group"] = f"%{assignment_group.strip()}%"

    if not conditions:
        return {
            "status": "error",
            "message": "Provide at least one filter parameter (incident_number, cmdb_ci, rack_id, state, priority, or assignment_group).",
        }

    where_clause = " AND ".join(conditions)
    query = f"""
        SELECT
            sys_id,
            number,
            cmdb_ci,
            rack_id,
            state,
            priority,
            assignment_group,
            short_description,
            close_notes,
            opened_at,
            resolved_at,
            linked_jira
        FROM servicenow_incidents
        WHERE {where_clause}
        ORDER BY opened_at DESC
        LIMIT 25;
    """

    db = CloudPostgresClient()
    try:
        rows = db.execute_sql(query, params=params)
        return {
            "status": "success",
            "count": len(rows),
            "incidents": rows,
        }
    except Exception as e:
        return {
            "status": "error",
            "message": str(e),
        }
    finally:
        db.close()