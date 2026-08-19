"""
raster_service.py — Windowed COG reads with CRS reprojection.

Discovers COGs in data/cog/ at startup, caches their bounds and CRS,
then provides query_point(lat, lon) which does a 1x1 pixel windowed
read on every COG that covers the coordinate.
"""

import time
from pathlib import Path
from typing import Optional

import pyproj
import rasterio
from rasterio.windows import Window

# ── Config ────────────────────────────────────────────────────────────────────
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_COG_DIR      = _PROJECT_ROOT / "data" / "cog"
_METADATA_DIR = _PROJECT_ROOT / "data" / "merged"

_BAND_NAMES = ["B2_Green", "B3_Red", "B4_NIR", "B5_SWIR"]

# ── In-memory registry (populated on startup) ─────────────────────────────────
# Each entry: { scene_id, cog_path, bbox_wgs84, crs, epsg, transformer, meta }
_cog_registry: list[dict] = []


def load_cogs() -> None:
    """
    Discover all *_cog.tif files, open each briefly to cache bounds/CRS,
    then close. Called once during FastAPI startup.
    """
    global _cog_registry
    _cog_registry = []

    cog_files = sorted(_COG_DIR.glob("*_cog.tif"))
    if not cog_files:
        print(f"[Raster] WARNING: No COG files found in {_COG_DIR}")
        return

    for cog_path in cog_files:
        scene_id = cog_path.stem.replace("_cog", "")

        with rasterio.open(cog_path) as src:
            native_bounds = src.bounds
            crs = src.crs
            epsg = crs.to_epsg()

            # Transformer: WGS84 -> raster native CRS (for query-time reprojection)
            transformer = pyproj.Transformer.from_crs(
                "EPSG:4326", crs, always_xy=True
            )

            # Pre-compute WGS84 bbox for fast point-in-bbox checks
            to_wgs84 = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
            ul = to_wgs84.transform(native_bounds.left,  native_bounds.top)
            lr = to_wgs84.transform(native_bounds.right, native_bounds.bottom)
            bbox_wgs84 = {
                "west":  min(ul[0], lr[0]),
                "east":  max(ul[0], lr[0]),
                "south": min(ul[1], lr[1]),
                "north": max(ul[1], lr[1]),
            }

            band_count = src.count
            nodata     = src.nodata
            width      = src.width
            height     = src.height

        # Load sidecar metadata (best-effort)
        meta = _load_sidecar(scene_id)

        _cog_registry.append({
            "scene_id":    scene_id,
            "cog_path":    cog_path,
            "bbox_wgs84":  bbox_wgs84,
            "epsg":        epsg,
            "transformer": transformer,
            "band_count":  band_count,
            "nodata":      nodata,
            "width":       width,
            "height":      height,
            "meta":        meta,
        })

        print(f"[Raster] Registered: {scene_id}  "
              f"EPSG:{epsg}  "
              f"bbox=[{bbox_wgs84['west']:.3f}, {bbox_wgs84['south']:.3f}, "
              f"{bbox_wgs84['east']:.3f}, {bbox_wgs84['north']:.3f}]")

    print(f"[Raster] {len(_cog_registry)} COG(s) registered and ready.")


def _load_sidecar(scene_id: str) -> dict:
    """Load sidecar metadata JSON for enriching query responses."""
    meta_path = _METADATA_DIR / f"{scene_id}_metadata.json"
    if not meta_path.exists():
        return {}
    try:
        import json
        with open(meta_path) as f:
            return json.load(f)
    except Exception:
        return {}


def _point_in_bbox(lon: float, lat: float, bbox: dict) -> bool:
    """Fast bounding-box check before opening a raster file."""
    return (
        bbox["west"]  <= lon <= bbox["east"] and
        bbox["south"] <= lat <= bbox["north"]
    )


def query_point(lat: float, lon: float) -> list[dict]:
    """
    Perform 1x1 windowed reads at (lat, lon) across all registered COGs.

    Returns a list of result dicts — one per COG that covers the coordinate.
    Empty list if no COG covers the point.
    Each result includes scene metadata, pixel values per band, and read timing.
    """
    results = []

    for entry in _cog_registry:
        # Fast bbox pre-filter — avoid opening file for distant points
        if not _point_in_bbox(lon, lat, entry["bbox_wgs84"]):
            continue

        scene_id    = entry["scene_id"]
        cog_path    = entry["cog_path"]
        transformer = entry["transformer"]
        meta        = entry["meta"]

        t_start = time.perf_counter()

        try:
            # Reproject WGS84 -> raster native CRS
            x_native, y_native = transformer.transform(lon, lat)

            with rasterio.open(cog_path) as src:
                # Pixel index from native coordinates
                row, col = src.index(x_native, y_native)

                # Bounds check (index() doesn't raise on OOB)
                if not (0 <= row < src.height and 0 <= col < src.width):
                    continue

                # 1x1 windowed read — this is the partial-read magic
                window = Window(col, row, 1, 1)
                data   = src.read(window=window)   # shape: (bands, 1, 1)

            elapsed_ms = (time.perf_counter() - t_start) * 1000

            # Build per-band value dict
            band_values = {}
            for b_idx in range(data.shape[0]):
                band_name = _BAND_NAMES[b_idx] if b_idx < len(_BAND_NAMES) else f"band_{b_idx+1}"
                band_values[band_name] = int(data[b_idx, 0, 0])

            # Check for nodata
            nodata = entry["nodata"]
            if nodata is not None and all(v == nodata for v in band_values.values()):
                continue   # All bands are nodata — point is outside valid data extent

            results.append({
                "item_id":      f"{scene_id}-scene",
                "scene_id":     scene_id,
                "date":         meta.get("date_of_pass", ""),
                "platform":     meta.get("satellite", "IRS-R2"),
                "sensor":       meta.get("sensor", "LISS-III"),
                "crs":          f"EPSG:{entry['epsg']}",
                "pixel_coords": {"row": int(row), "col": int(col)},
                "pixel_values": band_values,
                "read_time_ms": round(elapsed_ms, 2),
            })

        except Exception as exc:
            # Log but don't crash — skip this COG and continue to others
            print(f"[Raster] WARNING: Error reading {scene_id} at "
                  f"({lat}, {lon}): {exc}")
            continue

    return results


def get_registry_info() -> list[dict]:
    """Return lightweight registry info for the health-check endpoint."""
    return [
        {
            "scene_id": e["scene_id"],
            "epsg":     e["epsg"],
            "bbox":     e["bbox_wgs84"],
            "bands":    e["band_count"],
        }
        for e in _cog_registry
    ]
