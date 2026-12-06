from typing import Any, Optional
from db import CloudPostgresClient


def lookup_cmdb_assets(
    host_name: Optional[str] = None,
    rack_id: Optional[str] = None,
    location_keyword: Optional[str] = None,
    assignment_group: Optional[str] = None,
    device_type: Optional[str] = None,
) -> dict[str, Any]:
    """
    Use this tool first when resolving where a server lives, who owns it, or what its paired replica is.
    Accepts any combination of filter parameters to query the servicenow_cmdb_ci hardware assets table.

    Args:
        host_name: Spoken server ID (e.g., "pay-db-04", "auth-api-02"). Maps to column 'name'.
        rack_id: Rack identifier (e.g., "Rack 4B", "4B"). Maps to column 'rack_id'.
        location_keyword: City, hall, or site check (e.g., "Mumbai", "Pune", "Hall B"). Maps to column 'location'.
        assignment_group: Owning team name (e.g., "Infra-DB", "NetOps-Core"). Maps to column 'assignment_group'.
        device_type: Hardware class filter (e.g., "linux_server", "switch", "pdu", "router", "storage"). Maps to column 'sys_class_name'.
    """
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if host_name and host_name.strip():
        # Normalized ILIKE: strips spaces/hyphens so spoken "pay db 04" matches "pay-db-04"
        normalized_host = host_name.strip().replace(" ", "").replace("-", "")
        conditions.append("REPLACE(REPLACE(name, '-', ''), ' ', '') ILIKE :host_name")
        params["host_name"] = f"%{normalized_host}%"

    if rack_id and rack_id.strip():
        # Normalized ILIKE: strips spaces/hyphens so "4B" or "rack-4b" matches "Rack 4B"
        normalized_rack = rack_id.strip().replace(" ", "").replace("-", "")
        conditions.append("REPLACE(REPLACE(rack_id, '-', ''), ' ', '') ILIKE :rack_id")
        params["rack_id"] = f"%{normalized_rack}%"

    if location_keyword and location_keyword.strip():
        # %keyword% ILIKE
        conditions.append("location ILIKE :location_keyword")
        params["location_keyword"] = f"%{location_keyword.strip()}%"

    if assignment_group and assignment_group.strip():
        # ILIKE
        conditions.append("assignment_group ILIKE :assignment_group")
        params["assignment_group"] = f"%{assignment_group.strip()}%"

    if device_type and device_type.strip():
        # ILIKE (matches e.g. "switch" inside "cmdb_ci_ip_switch")
        conditions.append("sys_class_name ILIKE :device_type")
        params["device_type"] = f"%{device_type.strip()}%"

    if not conditions:
        return {
            "status": "error",
            "message": "Provide at least one filter parameter (host_name, rack_id, location_keyword, assignment_group, or device_type).",
        }

    where_clause = " AND ".join(conditions)
    query = f"""
        SELECT
            sys_id,
            name,
            sys_class_name,
            location,
            rack_id,
            ip_address,
            serial_number,
            model_id,
            operational_status,
            assignment_group,
            support_group,
            business_criticality,
            paired_replica,
            owned_by
        FROM servicenow_cmdb
        WHERE {where_clause}
        LIMIT 25;
    """

    db = CloudPostgresClient()
    try:
        rows = db.execute_sql(query, params=params)
        return {
            "status": "success",
            "count": len(rows),
            "assets": rows,
        }
    except Exception as e:
        return {
            "status": "error",
            "message": str(e),
        }
    finally:
        db.close()