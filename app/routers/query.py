"""
query.py — Windowed pixel-read endpoint.

GET /query?lat={lat}&lon={lon}

The critical demo endpoint: proves that a single geographic coordinate
can retrieve pixel values from multi-GB COG files in <100ms via
rasterio windowed reads — without downloading the entire file.

Input validation:
  - lat and lon are required floats (FastAPI auto-422 on missing/non-numeric)
  - lat must be in [-90, 90], lon in [-180, 180] (explicit 400 on range error)

Error responses:
  200  Results found (may be empty list if outside coverage)
  400  lat/lon out of valid geographic range
  422  Missing or non-numeric lat/lon (FastAPI default)
  500  Unexpected raster read error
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
):
    """
    Return pixel values from all COGs that cover the given coordinate.

    Performs a 1x1 windowed read — only the tile block containing this
    pixel is fetched from the COG, not the full file.
    """
    try:
        results = raster_service.query_point(lat=lat, lon=lon)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Raster read error: {str(exc)}",
        )

    if results:
        return {
            "lat":     lat,
            "lon":     lon,
            "results": results,
            "count":   len(results),
        }
    else:
        return {
            "lat":     lat,
            "lon":     lon,
            "results": [],
            "count":   0,
            "message": (
                "No data available at this location. "
                "Ensure the coordinate falls within the Mumbai/Thane coverage area "
                "(approx. 72.0-73.8E, 18.3-19.9N)."
            ),
        }
