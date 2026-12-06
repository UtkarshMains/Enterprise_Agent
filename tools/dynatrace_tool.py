import json
from typing import Any, Optional
from db import CloudPostgresClient


def lookup_dynatrace_alerts(
    problem_id: Optional[str] = None,
    host_name: Optional[str] = None,
    rack_id: Optional[str] = None,
    status: str = "OPEN",
    severity_level: Optional[str] = None,
) -> dict[str, Any]:
    """
    Use this tool for live Dynatrace infrastructure alerts, 15-minute telemetry spikes, and root cause hints.
    Defaults to status="OPEN" unless the technician explicitly asks about closed or all historical alerts.

    Args:
        problem_id: Direct Dynatrace problem ID lookup (e.g., "DT-904", "904"). Maps to column 'problemid'.
        host_name: Affected host / entity name (e.g., "pay-db-04", "core-sw-01"). Maps to column 'affectedentity'.
        rack_id: Rack identifier to catch co-located alerts (e.g., "Rack 4B", "4B"). Maps to column 'rack'.
        status: Alert status filter — defaults to "OPEN". Pass "CLOSED" for closed alerts or "ALL" to bypass status filtering.
        severity_level: Optional severity filter (RESOURCE_CONTENTION, AVAILABILITY, ERROR, PERFORMANCE, CUSTOM_ALERT). Maps to column 'severitylevel'.
    """
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if problem_id and problem_id.strip():
        # Exact / ILIKE lookup (handles spoken "DT 904" or "DT-904")
        clean_id = problem_id.strip().replace(" ", "-")
        conditions.append("problemid ILIKE :problem_id")
        params["problem_id"] = f"%{clean_id}%"

    if host_name and host_name.strip():
        # Normalized ILIKE: strips spaces/hyphens so spoken "pay db 04" matches "pay-db-04"
        normalized_host = host_name.strip().replace(" ", "").replace("-", "")
        conditions.append("REPLACE(REPLACE(affectedentity, '-', ''), ' ', '') ILIKE :host_name")
        params["host_name"] = f"%{normalized_host}%"

    if rack_id and rack_id.strip():
        # Normalized ILIKE: strips spaces/hyphens so "4B" or "rack-4b" matches "Rack 4B"
        normalized_rack = rack_id.strip().replace(" ", "").replace("-", "")
        conditions.append("REPLACE(REPLACE(rack, '-', ''), ' ', '') ILIKE :rack_id")
        params["rack_id"] = f"%{normalized_rack}%"

    if severity_level and severity_level.strip():
        # ILIKE match on severitylevel
        conditions.append("severitylevel ILIKE :severity_level")
        params["severity_level"] = f"%{severity_level.strip()}%"

    # Default status to "OPEN" unless explicitly "ALL"
    status_clean = (status or "OPEN").strip().upper()
    if status_clean != "ALL":
        conditions.append("UPPER(status) = :status")
        params["status"] = status_clean

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    query = f"""
        SELECT
            problemid,
            status,
            severitylevel,
            impactlevel,
            title,
            affectedentity,
            rack,
            starttime,
            metrics_last_15m,
            rootcausehint,
            recommendedrunbook
        FROM dynatrace_alerts
        {where_clause}
        ORDER BY starttime DESC
        LIMIT 25;
    """

    db = CloudPostgresClient()
    try:
        rows = db.execute_sql(query, params=params)

        # Parse JSON-string metrics_last_15m back into a dict so the LLM receives clean structured JSON
        formatted_alerts = []
        for row in rows:
            alert = dict(row)
            raw_metrics = alert.get("metrics_last_15m")
            if isinstance(raw_metrics, str):
                try:
                    alert["metrics_last_15m"] = json.loads(raw_metrics)
                except json.JSONDecodeError:
                    pass
            formatted_alerts.append(alert)

        return {
            "status": "success",
            "count": len(formatted_alerts),
            "alerts": formatted_alerts,
        }
    except Exception as e:
        return {
            "status": "error",
            "message": str(e),
        }
    finally:
        db.close()
