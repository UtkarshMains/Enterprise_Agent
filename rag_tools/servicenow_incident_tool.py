from typing import Any, Optional
from qdrant_client import models
from rag_tools.qdrant_config import embed_query, qdrant_client

INCIDENTS_COLLECTION = "enterprise_knowledge"


def search_servicenow_incidents(
    query: str,
    cmdb_ci: Optional[str] = None,
    rack_id: Optional[str] = None,
    assignment_group: Optional[str] = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Search ServiceNow incident history and past resolutions.

    Filtering rules:
    - Only pass `cmdb_ci` if the user explicitly names a host/CI (e.g., "pay-db-04", "auth-api-02").
    - Only pass `rack_id` if the user explicitly names a rack (e.g., "Rack 4B", "Rack 2B").
    - Only pass `assignment_group` if the user explicitly names a support team (e.g., "Infra-DB").
    - Leave optional parameters as None when not explicitly named so Hybrid Dense + BM25
      search runs across all incidents.

    Args:
        query: Search query describing the issue, symptom, or past fix to look up.
        cmdb_ci: Optional exact host or configuration item name (e.g., "pay-db-04").
        rack_id: Optional exact rack location (e.g., "Rack 4B").
        assignment_group: Optional exact ServiceNow assignment group (e.g., "Infra-DB").
        limit: Maximum number of matching incidents to return.
    """
    must_conditions: list[models.FieldCondition] = [
        models.FieldCondition(
            key="source_type",
            match=models.MatchValue(value="servicenow_incident"),
        )
    ]
    applied_filters: dict[str, str] = {}

    if cmdb_ci and cmdb_ci.strip():
        clean_host = cmdb_ci.strip()
        must_conditions.append(
            models.FieldCondition(
                key="cmdb_ci",
                match=models.MatchValue(value=clean_host),
            )
        )
        applied_filters["cmdb_ci"] = clean_host

    if rack_id and rack_id.strip():
        clean_rack = rack_id.strip()
        must_conditions.append(
            models.FieldCondition(
                key="rack_id",
                match=models.MatchValue(value=clean_rack),
            )
        )
        applied_filters["rack_id"] = clean_rack

    if assignment_group and assignment_group.strip():
        clean_group = assignment_group.strip()
        must_conditions.append(
            models.FieldCondition(
                key="assignment_group",
                match=models.MatchValue(value=clean_group),
            )
        )
        applied_filters["assignment_group"] = clean_group

    query_filter = models.Filter(must=must_conditions)
    dense_vector = embed_query(query)
    prefetch_limit = max(limit * 4, 15)

    response = qdrant_client.query_points(
        collection_name=INCIDENTS_COLLECTION,
        prefetch=[
            models.Prefetch(
                query=dense_vector,
                filter=query_filter,
                limit=prefetch_limit,
            ),
            models.Prefetch(
                query=models.TextQuery(text=query),
                using="text",
                filter=query_filter,
                limit=prefetch_limit,
            ),
        ],
        query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=limit,
        with_payload=True,
    )

    results = []
    for point in response.points:
        payload = point.payload or {}
        results.append(
            {
                "score": round(point.score, 4),
                "number": payload.get("number"),
                "cmdb_ci": payload.get("cmdb_ci"),
                "rack_id": payload.get("rack_id"),
                "priority": payload.get("priority"),
                "state": payload.get("state"),
                "assignment_group": payload.get("assignment_group"),
                "linked_jira": payload.get("linked_jira"),
                "opened_at": payload.get("opened_at"),
                "resolved_at": payload.get("resolved_at"),
                "details": payload.get("text"),
            }
        )

    return {
        "collection": INCIDENTS_COLLECTION,
        "applied_filters": applied_filters or None,
        "count": len(results),
        "results": results,
    }