from typing import Any, Optional
from qdrant_client import models
from rag_tools.qdrant_config import embed_query, qdrant_client

RUNBOOKS_COLLECTION = "markdown_docs"


def search_confluence_runbooks(
    query: str,
    doc_id: Optional[str] = None,
    owner: Optional[str] = None,
    limit: int = 3,
) -> dict[str, Any]:
    """Search Confluence SOPs and operational runbooks.

    Filtering rules:
    - Only pass `doc_id` if the user explicitly names a runbook ID (e.g., "OPS-214", "OPS-308").
    - Only pass `owner` if the user explicitly names an owning team (e.g., "Infra-DB", "NetOps-Core").
    - Leave both as None for hostnames, error messages, or general symptoms so Hybrid
      Dense + BM25 search finds the best match without over-filtering.

    Args:
        query: Search query describing the symptom, hostname, error, or procedure needed.
        doc_id: Optional runbook document ID (e.g., "OPS-214").
        owner: Optional owning team name (e.g., "Infra-DB", "NetOps-Core").
        limit: Maximum number of matching runbooks to return.
    """
    must_conditions: list[models.FieldCondition] = []
    applied_filters: dict[str, str] = {}

    if doc_id and doc_id.strip():
        clean_doc_id = doc_id.strip()
        must_conditions.append(
            models.FieldCondition(
                key="file_name",
                match=models.MatchText(text=clean_doc_id),
            )
        )
        applied_filters["doc_id"] = clean_doc_id

    if owner and owner.strip():
        clean_owner = owner.strip()
        must_conditions.append(
            models.FieldCondition(
                key="content",
                match=models.MatchText(text=clean_owner),
            )
        )
        applied_filters["owner"] = clean_owner

    query_filter = models.Filter(must=must_conditions) if must_conditions else None
    dense_vector = embed_query(query)
    prefetch_limit = max(limit * 4, 15)

    response = qdrant_client.query_points(
        collection_name=RUNBOOKS_COLLECTION,
        prefetch=[
            models.Prefetch(
                query=dense_vector,
                filter=query_filter,
                limit=prefetch_limit,
            ),
            models.Prefetch(
                query=models.TextQuery(text=query),
                using="content",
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
        file_name = payload.get("file_name", "")
        derived_doc_id = file_name.split("_")[0] if "_" in file_name else file_name
        results.append(
            {
                "score": round(point.score, 4),
                "doc_id": derived_doc_id,
                "file_name": file_name,
                "file_path": payload.get("file_path"),
                "content": payload.get("content"),
            }
        )

    return {
        "collection": RUNBOOKS_COLLECTION,
        "applied_filters": applied_filters or None,
        "count": len(results),
        "results": results,
    }