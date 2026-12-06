from typing import Any, Optional
from db import CloudPostgresClient


def lookup_jira_hardware_issues(
    jira_key: Optional[str] = None,
    servicenow_ref: Optional[str] = None,
    host_or_keyword: Optional[str] = None,
    status: Optional[str] = None,
    assignee: Optional[str] = None,
    priority: Optional[str] = None,
) -> dict[str, Any]:
    """
    Use this tool to query engineering bugs, hardware RMAs, and linked ServiceNow issues in Jira.
    Accepts any combination of filter parameters to query the jira_hardware_issues table.

    Args:
        jira_key: Direct Jira ticket lookup (e.g., "INFRA-305", "305"). Maps to column 'key'.
        servicenow_ref: Linked ServiceNow incident number (e.g., "INC-88410"). Maps to column 'servicenow_ref'.
        host_or_keyword: Server hostname (e.g., "k8s-worker-09", "pay-db-04"), rack ("Rack-4B"), or symptom ("memory-leak", "kernel-panic", "PSU"). Searches both 'labels' and 'summary'.
        status: Ticket status or alias ("open" maps to 'Open', 'In Progress').
        assignee: Engineer name (e.g., "Rajesh", "Sneha"). Maps to column 'assignee'.
        priority: Priority level ("Critical", "High", or "Medium"). Maps to column 'priority'.
    """
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if jira_key and jira_key.strip():
        # Exact / ILIKE lookup (handles spoken "INFRA 305" or "INFRA-305")
        clean_key = jira_key.strip().replace(" ", "-")
        conditions.append("key ILIKE :jira_key")
        params["jira_key"] = f"%{clean_key}%"

    if servicenow_ref and servicenow_ref.strip():
        # Exact / ILIKE cross-tool join (handles spoken "INC 88410" or "INC-88410")
        clean_ref = servicenow_ref.strip().replace(" ", "-")
        conditions.append("servicenow_ref ILIKE :servicenow_ref")
        params["servicenow_ref"] = f"%{clean_ref}%"

    if host_or_keyword and host_or_keyword.strip():
        # Searches both JSON-serialized 'labels' array and 'summary'
        # Also checks normalized hyphen-stripped form so "pay db 04" matches "pay-db-04"
        kw = host_or_keyword.strip()
        normalized_kw = kw.replace(" ", "").replace("-", "")
        conditions.append(
            """(
                labels ILIKE :host_or_keyword
                OR summary ILIKE :host_or_keyword
                OR REPLACE(REPLACE(labels, '-', ''), ' ', '') ILIKE :normalized_kw
                OR REPLACE(REPLACE(summary, '-', ''), ' ', '') ILIKE :normalized_kw
            )"""
        )
        params["host_or_keyword"] = f"%{kw}%"
        params["normalized_kw"] = f"%{normalized_kw}%"

    if status and status.strip():
        # Smart alias mapping
        status_clean = status.strip().lower()
        if status_clean in {"open", "active", "unresolved"}:
            conditions.append("status IN ('Open', 'In Progress')")
        elif status_clean in {"closed", "resolved", "done"}:
            conditions.append("status IN ('Done', 'Closed', 'Resolved')")
        else:
            conditions.append("status ILIKE :status")
            params["status"] = f"%{status.strip()}%"

    if assignee and assignee.strip():
        # %keyword% ILIKE
        conditions.append("assignee ILIKE :assignee")
        params["assignee"] = f"%{assignee.strip()}%"

    if priority and priority.strip():
        # ILIKE
        conditions.append("priority ILIKE :priority")
        params["priority"] = f"%{priority.strip()}%"

    if not conditions:
        return {
            "status": "error",
            "message": "Provide at least one filter parameter (jira_key, servicenow_ref, host_or_keyword, status, assignee, or priority).",
        }

    where_clause = " AND ".join(conditions)
    query = f"""
        SELECT
            key,
            project,
            issuetype,
            summary,
            priority,
            status,
            assignee,
            labels,
            servicenow_ref
        FROM jira_hardware_issues
        WHERE {where_clause}
        LIMIT 25;
    """

    db = CloudPostgresClient()
    try:
        rows = db.execute_sql(query, params=params)
        return {
            "status": "success",
            "count": len(rows),
            "issues": rows,
        }
    except Exception as e:
        return {
            "status": "error",
            "message": str(e),
        }
    finally:
        db.close()