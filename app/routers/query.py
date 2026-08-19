"""
query.py — Scene-specific windowed pixel-read endpoint.

GET /query?lat={lat}&lon={lon}&scene_id={scene_id}

Returns a single-scene response with band telemetry, NDVI, and
window-read efficiency metrics.
"""

from fastapi import APIRouter, HTTPException, Query

from app.services import raster_service

router = APIRouter(tags=["Query"])


@router.get("/query")
def query_pixel(
    lat: float = Query(
        ...,
        description="Latitude in decimal degrees (WGS84)",
        ge=-90.0,
        le=90.0,
    ),
    lon: float = Query(
        ...,
        description="Longitude in decimal degrees (WGS84)",
        ge=-180.0,
        le=180.0,
    ),
    scene_id: str = Query(
        "R2317MAY2026",
        description="Scene identifier matching the COG filename prefix",
    ),
):
    """
    Return pixel values from the requested COG scene.

    Performs a 1x1 windowed read — only the tile block containing this
    pixel is fetched from the COG, not the full file.
    """
    try:
        result = raster_service.query_scene_point(
            scene_id=scene_id,
            lat=lat,
            lon=lon,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Raster read error: {str(exc)}",
        )

    return result


@router.get("/diff")
def diff_pixel(
    lat: float = Query(
        ...,
        description="Latitude in decimal degrees (WGS84)",
        ge=-90.0,
        le=90.0,
    ),
    lon: float = Query(
        ...,
        description="Longitude in decimal degrees (WGS84)",
        ge=-180.0,
        le=180.0,
    ),
):
    """Compare May and July scenes at the requested coordinate."""
    try:
        return raster_service.query_diff_point(lat=lat, lon=lon)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Raster read error: {str(exc)}")
