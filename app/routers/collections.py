"""
collections.py — Endpoints for STAC collections and their items.

GET /collections                      → list all collections
GET /collections/{collection_id}/items → GeoJSON FeatureCollection of items
"""

from fastapi import APIRouter, HTTPException

from app.services import stac_service

router = APIRouter(tags=["Collections"])


@router.get("/collections")
def list_collections():
    """Return all STAC collections in the catalog."""
    collections = stac_service.get_collections()
    return {
        "collections": collections,
        "numberMatched": len(collections),
        "numberReturned": len(collections),
        "links": [{"rel": "self", "href": "/collections"}],
    }


@router.get("/collections/{collection_id}/items")
def list_items(collection_id: str):
    """Return all STAC Items in a collection as a GeoJSON FeatureCollection."""
    result = stac_service.get_items(collection_id)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail=f"Collection '{collection_id}' not found.",
        )
    return result
