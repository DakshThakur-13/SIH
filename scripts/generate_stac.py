"""
generate_stac.py — Generate a STAC Catalog/Collection/Items from COG files.

Reads each *_cog.tif from data/cog/ alongside the sidecar *_metadata.json
from data/merged/, and builds:

  Catalog  "bhuvan-etl-catalog"
    └── Collection  "resourcesat2-liss3-mumbai"
          ├── Item  "R2304JUL2026-scene"  (July COG)
          └── Item  "R2317MAY2026-scene"  (May COG)

Output written as self-contained static JSON to data/stac/.
The API (Phase 4) will load this catalog at startup.

Usage:
    python scripts/generate_stac.py
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyproj
import pystac
import rasterio
from shapely.geometry import box, mapping

# ── Configuration ────────────────────────────────────────
PROJECT_ROOT  = Path(__file__).resolve().parent.parent
COG_DIR       = PROJECT_ROOT / "data" / "cog"
METADATA_DIR  = PROJECT_ROOT / "data" / "merged"
STAC_DIR      = PROJECT_ROOT / "data" / "stac"

CATALOG_ID    = "bhuvan-etl-catalog"
COLLECTION_ID = "resourcesat2-liss3-mumbai"

# Band metadata for EO extension
EO_BANDS = [
    {"name": "B2", "common_name": "green",  "description": "Green band (0.52-0.59 um)"},
    {"name": "B3", "common_name": "red",    "description": "Red band (0.62-0.68 um)"},
    {"name": "B4", "common_name": "nir",    "description": "Near-Infrared band (0.77-0.86 um)"},
    {"name": "B5", "common_name": "swir16", "description": "Short-Wave Infrared band (1.55-1.70 um)"},
]
# ─────────────────────────────────────────────────────────


def load_sidecar(scene_id: str) -> dict:
    """
    Load the sidecar metadata JSON for a scene.
    scene_id is e.g. 'R2304JUL2026' (the short prefix used for filenames).
    """
    meta_path = METADATA_DIR / f"{scene_id}_metadata.json"
    if not meta_path.exists():
        print(f"  WARNING: No sidecar metadata found at {meta_path}")
        return {}
    with open(meta_path) as f:
        return json.load(f)


def cog_bbox_and_geometry(cog_path: Path) -> tuple[list[float], dict]:
    """
    Extract bounding box and GeoJSON footprint polygon from a COG,
    reprojected to EPSG:4326 (WGS84 geographic).

    Returns:
        bbox:     [west, south, east, north]
        geometry: GeoJSON Polygon dict
    """
    with rasterio.open(cog_path) as src:
        # Build transformer: raster CRS -> WGS84
        transformer = pyproj.Transformer.from_crs(
            src.crs,
            "EPSG:4326",
            always_xy=True,
        )

        bounds = src.bounds  # native CRS (UTM Zone 43)

        # Transform all 4 corners to WGS84
        corners_native = [
            (bounds.left,  bounds.top),     # UL
            (bounds.right, bounds.top),     # UR
            (bounds.right, bounds.bottom),  # LR
            (bounds.left,  bounds.bottom),  # LL
        ]
        corners_wgs84 = [transformer.transform(x, y) for x, y in corners_native]

        lons = [c[0] for c in corners_wgs84]
        lats = [c[1] for c in corners_wgs84]

        west  = min(lons)
        east  = max(lons)
        south = min(lats)
        north = max(lats)

        bbox = [west, south, east, north]

        # Build a proper bounding box polygon (shapely -> GeoJSON)
        footprint = box(west, south, east, north)
        geometry  = mapping(footprint)

    return bbox, geometry


def parse_datetime(meta: dict) -> datetime:
    """
    Parse the scene acquisition datetime from sidecar metadata.
    Falls back to current UTC time if parsing fails.
    """
    date_str = meta.get("date_of_pass", "")
    time_str = meta.get("scene_center_time", "")

    # Try parsing "2026-07-04" + "04-JUL-2026 05:21:47.699772"
    if date_str and time_str:
        try:
            # Extract just the time portion from the full datetime string
            time_part = time_str.split(" ")[-1]          # "05:21:47.699772"
            time_part = time_part.split(".")[0]           # "05:21:47"
            dt = datetime.strptime(
                f"{date_str} {time_part}", "%Y-%m-%d %H:%M:%S"
            )
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass

    # Fallback: parse just the date
    if date_str:
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass

    print("  WARNING: Could not parse datetime, using current UTC time")
    return datetime.now(timezone.utc)


def make_item(cog_path: Path, scene_id: str, meta: dict) -> pystac.Item:
    """Build a STAC Item for one COG scene."""

    item_id = f"{scene_id}-scene"
    print(f"\n  Building Item: {item_id}")

    # Spatial extent
    bbox, geometry = cog_bbox_and_geometry(cog_path)
    print(f"  BBox (WGS84): [{bbox[0]:.4f}, {bbox[1]:.4f}, {bbox[2]:.4f}, {bbox[3]:.4f}]")

    # Temporal
    dt = parse_datetime(meta)
    print(f"  Datetime:     {dt.isoformat()}")

    # Properties
    properties = {
        "platform":          meta.get("satellite", "IRS-R2"),
        "instruments":       [meta.get("sensor", "LISS-III")],
        "gsd":               meta.get("resolution_along", 24.0),
        "proj:epsg":         32643,
        "sat:orbit_state":   "descending",
        "processing:level":  meta.get("processing_level", "STD"),
        "path":              meta.get("path", ""),
        "row":               meta.get("row", ""),
        "sun_azimuth":       meta.get("sun_azimuth"),
        "sun_elevation":     meta.get("sun_elevation"),
        "scene_center_lat":  meta.get("scene_center_lat"),
        "scene_center_lon":  meta.get("scene_center_lon"),
        "bits_per_pixel":    meta.get("bits_per_pixel", 10),
        "source_product_id": meta.get("product_id", ""),
    }

    # Build Item
    item = pystac.Item(
        id=item_id,
        geometry=geometry,
        bbox=bbox,
        datetime=dt,
        properties=properties,
    )

    # Add COG asset
    # Use a relative path from the STAC item's location to the COG
    # The API will resolve this to an absolute path at runtime
    cog_rel_path = f"../../../data/cog/{cog_path.name}"

    item.add_asset(
        key="data",
        asset=pystac.Asset(
            href=cog_rel_path,
            title=f"Resourcesat-2 LISS-III 4-band COG ({scene_id})",
            media_type="image/tiff; application=geotiff; profile=cloud-optimized",
            roles=["data"],
            extra_fields={
                "eo:bands": EO_BANDS,
                "raster:bands": [
                    {"nodata": None, "data_type": "uint16", "bits_per_sample": 10}
                    for _ in EO_BANDS
                ],
            },
        ),
    )

    # Add thumbnail asset if JPEG preview exists in source folder
    source_folder = PROJECT_ROOT / meta.get("source_folder", "")
    jpg_files = list(source_folder.glob("*.jpg")) if source_folder.exists() else []
    # Filter out aux.xml-associated jpegs
    jpg_files = [j for j in jpg_files if not j.name.endswith(".aux.xml")]
    if jpg_files:
        # Pick the main scene JPEG (the one matching the folder name)
        scene_jpg = next(
            (j for j in jpg_files if meta.get("product_id", "") in j.name),
            jpg_files[0],
        )
        item.add_asset(
            key="thumbnail",
            asset=pystac.Asset(
                href=str(scene_jpg),
                title="Scene thumbnail",
                media_type="image/jpeg",
                roles=["thumbnail"],
            ),
        )
        print(f"  Thumbnail:    {scene_jpg.name}")

    return item


def main():
    print("=" * 60)
    print("  STAC Generator — Resourcesat-2 LISS-III")
    print(f"  Catalog:    {CATALOG_ID}")
    print(f"  Collection: {COLLECTION_ID}")
    print("=" * 60)

    # Find COG files
    cog_files = sorted(COG_DIR.glob("*_cog.tif"))
    if not cog_files:
        print(f"\nERROR: No *_cog.tif files found in {COG_DIR}")
        print("       Run scripts/convert_to_cog.py first.")
        sys.exit(1)

    print(f"\nFound {len(cog_files)} COG(s):")
    for f in cog_files:
        print(f"  - {f.name}")

    # ── Build Items ──────────────────────────────────────
    print("\nBuilding STAC Items...")
    items = []
    all_bboxes = []

    for cog_path in cog_files:
        # scene_id: "R2304JUL2026" from "R2304JUL2026_cog.tif"
        scene_id = cog_path.stem.replace("_cog", "")
        meta = load_sidecar(scene_id)
        item = make_item(cog_path, scene_id, meta)
        items.append(item)

        # Collect bbox for collection extent
        all_bboxes.append(item.bbox)

    # ── Collection spatial extent (union of all item bboxes) ──
    west  = min(b[0] for b in all_bboxes)
    south = min(b[1] for b in all_bboxes)
    east  = max(b[2] for b in all_bboxes)
    north = max(b[3] for b in all_bboxes)
    collection_bbox = [west, south, east, north]

    # Collection temporal extent
    datetimes = [item.datetime for item in items if item.datetime]
    t_start = min(datetimes) if datetimes else datetime.now(timezone.utc)
    t_end   = max(datetimes) if datetimes else datetime.now(timezone.utc)

    print(f"\nCollection extent:")
    print(f"  Spatial:  [{west:.4f}, {south:.4f}, {east:.4f}, {north:.4f}]")
    print(f"  Temporal: {t_start.date()} to {t_end.date()}")

    # ── Build Collection ─────────────────────────────────
    collection = pystac.Collection(
        id=COLLECTION_ID,
        description=(
            "Resourcesat-2 LISS-III multispectral imagery over the "
            "Mumbai/Thane metropolitan region. 4-band (Green, Red, NIR, SWIR), "
            "24m resolution, served as Cloud-Optimized GeoTIFFs."
        ),
        extent=pystac.Extent(
            spatial=pystac.SpatialExtent(bboxes=[collection_bbox]),
            temporal=pystac.TemporalExtent(intervals=[[t_start, t_end]]),
        ),
        title="Resourcesat-2 LISS-III — Mumbai/Thane Region",
        extra_fields={
            "platform":    "IRS-R2",
            "instruments": ["LISS-III"],
            "gsd":         24.0,
        },
    )

    # Add items to collection
    for item in items:
        collection.add_item(item)

    # ── Build Catalog ────────────────────────────────────
    catalog = pystac.Catalog(
        id=CATALOG_ID,
        description=(
            "Geospatial ETL Middleware Engine — ISRO Bhuvan Resourcesat-2 "
            "LISS-III data served as COG + STAC. Single-source prototype; "
            "MOSDAC and Bhoonidhi integration pending API access."
        ),
        title="Bhuvan ETL Catalog",
    )
    catalog.add_child(collection)

    # ── Save to disk ─────────────────────────────────────
    print(f"\nSaving STAC catalog to {STAC_DIR}...")
    STAC_DIR.mkdir(parents=True, exist_ok=True)

    catalog.normalize_hrefs(str(STAC_DIR))
    catalog.save(catalog_type=pystac.CatalogType.SELF_CONTAINED)

    print("\nSTAC output:")
    for f in sorted(STAC_DIR.rglob("*.json")):
        rel = f.relative_to(STAC_DIR)
        size = f.stat().st_size
        print(f"  {rel}  ({size} bytes)")

    # ── Validation ───────────────────────────────────────
    print("\nValidating saved catalog...")
    try:
        loaded = pystac.Catalog.from_file(str(STAC_DIR / "catalog.json"))
        loaded_items = list(loaded.get_all_items())
        print(f"  Re-loaded catalog OK")
        print(f"  Collections: {len(list(loaded.get_all_collections()))}")
        print(f"  Items:       {len(loaded_items)}")
        for it in loaded_items:
            print(f"    - {it.id}  |  {it.datetime.date()}  |  assets: {list(it.assets.keys())}")
    except Exception as e:
        print(f"  WARNING: Catalog reload validation failed: {e}")

    print("\n  STAC generation complete.")
    print(f"  Catalog root: {STAC_DIR / 'catalog.json'}")


if __name__ == "__main__":
    main()
