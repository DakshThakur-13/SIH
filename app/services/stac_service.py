"""
stac_service.py — Loads and queries the static STAC catalog at startup.

The catalog is loaded once from data/stac/catalog.json and held in memory.
All routers query this service rather than hitting the filesystem per-request.
"""

from pathlib import Path
from typing import Optional

import pystac

# ── Catalog location ──────────────────────────────────────────────────────────
_PROJECT_ROOT  = Path(__file__).resolve().parent.parent.parent
_CATALOG_PATH  = _PROJECT_ROOT / "data" / "stac" / "catalog.json"

# ── In-memory state (populated on startup) ────────────────────────────────────
_catalog: Optional[pystac.Catalog] = None


def load_catalog() -> None:
    """
    Load the STAC catalog from disk into memory.
    Called once during FastAPI startup event.
    Raises FileNotFoundError if catalog.json is missing.
    """
    global _catalog

    if not _CATALOG_PATH.exists():
        raise FileNotFoundError(
            f"STAC catalog not found at {_CATALOG_PATH}. "
            "Run scripts/generate_stac.py first."
        )

    _catalog = pystac.Catalog.from_file(str(_CATALOG_PATH))
    collections = list(_catalog.get_all_collections())
    items       = list(_catalog.get_all_items())
    print(f"[STAC] Loaded catalog '{_catalog.id}': "
          f"{len(collections)} collection(s), {len(items)} item(s)")


def _require_catalog() -> pystac.Catalog:
    """Return the loaded catalog, or raise if not yet loaded."""
    if _catalog is None:
        raise RuntimeError("STAC catalog not loaded. Call load_catalog() first.")
    return _catalog


# ── Public query helpers ──────────────────────────────────────────────────────

def get_collections() -> list[dict]:
    """Return all collections as serialisable dicts."""
    cat = _require_catalog()
    result = []
    for col in cat.get_all_collections():
        result.append(_collection_to_dict(col))
    return result


def get_collection(collection_id: str) -> Optional[dict]:
    """Return one collection by ID, or None if not found."""
    cat = _require_catalog()
    for col in cat.get_all_collections():
        if col.id == collection_id:
            return _collection_to_dict(col)
    return None


def get_items(collection_id: str) -> Optional[list[dict]]:
    """
    Return all items in a collection as a GeoJSON FeatureCollection dict.
    Returns None if the collection doesn't exist.
    """
    cat = _require_catalog()
    for col in cat.get_all_collections():
        if col.id == collection_id:
            features = [_item_to_dict(it) for it in col.get_all_items()]
            return {
                "type": "FeatureCollection",
                "features": features,
                "numberMatched": len(features),
                "numberReturned": len(features),
            }
    return None


def get_item(item_id: str) -> Optional[dict]:
    """Return a single STAC Item by ID, or None if not found."""
    cat = _require_catalog()
    for item in cat.get_all_items():
        if item.id == item_id:
            return _item_to_dict(item)
    return None


def get_all_items() -> list[dict]:
    """Return all items across all collections."""
    cat = _require_catalog()
    return [_item_to_dict(it) for it in cat.get_all_items()]


# ── Private serialisers ───────────────────────────────────────────────────────

def _collection_to_dict(col: pystac.Collection) -> dict:
    """Convert a pystac Collection to a plain dict safe for JSON serialisation."""
    ext = col.extent
    spatial  = ext.spatial.bboxes[0] if ext.spatial.bboxes else []
    temporal = ext.temporal.intervals[0] if ext.temporal.intervals else [None, None]

    return {
        "type":        "Collection",
        "id":          col.id,
        "title":       col.title or col.id,
        "description": col.description,
        "extent": {
            "spatial":  {"bbox": [spatial]},
            "temporal": {
                "interval": [[
                    temporal[0].isoformat() if temporal[0] else None,
                    temporal[1].isoformat() if temporal[1] else None,
                ]]
            },
        },
        "links": [{"rel": "items", "href": f"/collections/{col.id}/items"}],
        **(col.extra_fields or {}),
    }


def _item_to_dict(item: pystac.Item) -> dict:
    """Convert a pystac Item to a GeoJSON Feature dict."""
    return {
        "type":     "Feature",
        "stac_version": "1.0.0",
        "id":       item.id,
        "geometry": item.geometry,
        "bbox":     item.bbox,
        "datetime": item.datetime.isoformat() if item.datetime else None,
        "properties": item.properties or {},
        "assets": {
            key: {
                "href":       asset.href,
                "title":      asset.title,
                "type":       asset.media_type,
                "roles":      asset.roles or [],
                **(asset.extra_fields or {}),
            }
            for key, asset in item.assets.items()
        },
        "links": [
            {"rel": "self",       "href": f"/items/{item.id}"},
            {"rel": "collection", "href": f"/collections/{_get_collection_id(item)}"},
        ],
    }


def _get_collection_id(item: pystac.Item) -> str:
    """Safely extract the parent collection ID from an item."""
    try:
        parent = item.get_parent()
        if parent:
            return parent.id
    except Exception:
        pass
    return "unknown"
