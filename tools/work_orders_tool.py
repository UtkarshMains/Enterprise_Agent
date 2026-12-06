from typing import Any, Optional
from db import CloudPostgresClient


def lookup_servicenow_work_orders(
    work_order_number: Optional[str] = None,
    cmdb_ci: Optional[str] = None,
    part_keyword: Optional[str] = None,
    state: Optional[str] = None,
    assigned_to: Optional[str] = None,
    in_stock_only: Optional[bool] = None,
) -> dict[str, Any]:
    """
    Use this tool for physical hardware swaps, spare parts availability, and technician work orders.
    Accepts any combination of filter parameters to query the servicenow_work_orders table.

    Args:
        work_order_number: Direct work order lookup (e.g., "WO-4088", "4088"). Maps to column 'number'.
        cmdb_ci: Target hardware host / configuration item (e.g., "auth-api-02", "storage-san-03"). Maps to column 'cmdb_ci'.
        part_keyword: Spoken part query or SKU fragment (e.g., "PSU", "NVMe", "SFP", "blanking panel"). Searches both 'required_part_sku' and 'short_description'.
        state: Work order state or alias ("open" maps to 'Ready for Work', 'Assigned', 'Work In Progress').
        assigned_to: Technician name or queue status (e.g., "Rohit", "Unassigned"). Maps to column 'assigned_to'.
        in_stock_only: When True, filters for work orders where 'part_stock_available' > 0.
    """
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if work_order_number and work_order_number.strip():
        # Exact / ILIKE lookup (handles spoken "WO 4088" or "WO-4088")
        clean_num = work_order_number.strip().replace(" ", "-")
        conditions.append("number ILIKE :work_order_number")
        params["work_order_number"] = f"%{clean_num}%"

    if cmdb_ci and cmdb_ci.strip():
        # Normalized ILIKE: strips spaces/hyphens so spoken "auth api 02" matches "auth-api-02"
        normalized_ci = cmdb_ci.strip().replace(" ", "").replace("-", "")
        conditions.append("REPLACE(REPLACE(cmdb_ci, '-', ''), ' ', '') ILIKE :cmdb_ci")
        params["cmdb_ci"] = f"%{normalized_ci}%"

    if part_keyword and part_keyword.strip():
        # %keyword% ILIKE across both required_part_sku and short_description
        conditions.append(
            "(required_part_sku ILIKE :part_keyword OR short_description ILIKE :part_keyword)"
        )
        params["part_keyword"] = f"%{part_keyword.strip()}%"

    if state and state.strip():
        # Smart alias mapping
        state_clean = state.strip().lower()
        if state_clean in {"open", "active", "pending"}:
            conditions.append("state IN ('Ready for Work', 'Assigned', 'Work In Progress')")
        elif state_clean in {"closed", "completed", "done"}:
            conditions.append("state IN ('Closed Complete', 'Closed Incomplete', 'Cancelled')")
        else:
            conditions.append("state ILIKE :state")
            params["state"] = f"%{state.strip()}%"

    if assigned_to and assigned_to.strip():
        # %keyword% ILIKE
        conditions.append("assigned_to ILIKE :assigned_to")
        params["assigned_to"] = f"%{assigned_to.strip()}%"

    if in_stock_only is True:
        # Cast TEXT column safely to numeric/integer before checking > 0
        conditions.append("NULLIF(part_stock_available, '')::NUMERIC > 0")

    if not conditions:
        return {
            "status": "error",
            "message": "Provide at least one filter parameter (work_order_number, cmdb_ci, part_keyword, state, assigned_to, or in_stock_only=True).",
        }

    where_clause = " AND ".join(conditions)
    query = f"""
        SELECT *
        FROM servicenow_work_orders
        WHERE {where_clause}
        LIMIT 25;
    """

    db = CloudPostgresClient()
    try:
        rows = db.execute_sql(query, params=params)
        return {
            "status": "success",
            "count": len(rows),
            "work_orders": rows,
        }
    except Exception as e:
        return {
            "status": "error",
            "message": str(e),
        }
    finally:
        db.close()