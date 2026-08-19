"""
items.py — Endpoint for a single STAC Item by ID.

GET /items/{item_id} → full STAC Item JSON with asset links
"""

from fastapi import APIRouter, HTTPException

from app.services import stac_service

router = APIRouter(tags=["Items"])


@router.get("/items/{item_id}")
def get_item(item_id: str):
    """Return full STAC Item metadata including COG asset link."""
    item = stac_service.get_item(item_id)
    if item is None:
        raise HTTPException(
            status_code=404,
            detail=f"Item '{item_id}' not found.",
        )
    return item
