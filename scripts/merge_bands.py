"""
merge_bands.py — Merge separate single-band GeoTIFFs into multi-band GeoTIFFs.

For each Resourcesat-2 LISS-III scene folder (R23* directories), reads
BAND2.tif through BAND5.tif, validates they share the same CRS/dimensions/
transform/dtype, and writes a single 4-band GeoTIFF to data/merged/.

Also parses BAND_META.txt to extract satellite metadata and saves it as
a sidecar JSON file for STAC generation.

Usage:
    python scripts/merge_bands.py
"""

import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

# ── Configuration ────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "data" / "merged"
BAND_FILES = ["BAND2.tif", "BAND3.tif", "BAND4.tif", "BAND5.tif"]
BAND_DESCRIPTIONS = ["Green (B2)", "Red (B3)", "NIR (B4)", "SWIR (B5)"]
# ─────────────────────────────────────────────────────────


def discover_scene_folders(root: Path) -> list[Path]:
    """Find all R23* scene directories in the project root."""
    scenes = sorted([
        d for d in root.iterdir()
        if d.is_dir() and d.name.startswith("R23")
    ])
    if not scenes:
        print("ERROR: No scene folders found (expected R23* directories).")
        print(f"  Searched in: {root}")
    return scenes


def parse_band_meta(meta_path: Path) -> dict:
    """Parse BAND_META.txt into a dictionary of key-value pairs."""
    metadata = {}
    if not meta_path.exists():
        print(f"  WARNING: {meta_path.name} not found, metadata will be incomplete.")
        return metadata

    with open(meta_path, "r") as f:
        for line in f:
            line = line.strip()
            if "=" in line:
                key, _, value = line.partition("=")
                metadata[key.strip()] = value.strip()

    return metadata


def _safe_float(raw_meta: dict, key: str, default: float = 0.0) -> float:
    """Safely parse a float from metadata, returning default on missing/empty values."""
    val = raw_meta.get(key, "").strip()
    if not val:
        return default
    try:
        return float(val)
    except ValueError:
        print(f"  WARNING: Could not parse '{key}' as float: '{val}', using {default}")
        return default


def _safe_int(raw_meta: dict, key: str, default: int = 0) -> int:
    """Safely parse an int from metadata, returning default on missing/empty values."""
    val = raw_meta.get(key, "").strip()
    if not val:
        return default
    try:
        return int(val)
    except ValueError:
        print(f"  WARNING: Could not parse '{key}' as int: '{val}', using {default}")
        return default


def extract_scene_metadata(raw_meta: dict) -> dict:
    """Extract the fields we need for STAC generation from parsed BAND_META.txt."""
    # Parse date from "04-JUL-2026" format
    date_str = raw_meta.get("DateOfPass", "").strip()
    date_parsed = None
    if date_str:
        try:
            date_parsed = datetime.strptime(date_str, "%d-%b-%Y").strftime("%Y-%m-%d")
        except ValueError:
            print(f"  WARNING: Could not parse DateOfPass: '{date_str}'")

    return {
        "product_id": raw_meta.get("OTSProductID", ""),
        "satellite": raw_meta.get("SatID", ""),
        "sensor": raw_meta.get("Sensor", ""),
        "date_of_pass": date_parsed,
        "scene_center_time": raw_meta.get("SceneCenterTime", ""),
        "scene_center_lat": _safe_float(raw_meta, "SceneCenterLat"),
        "scene_center_lon": _safe_float(raw_meta, "SceneCenterLon"),
        "path": raw_meta.get("Path", ""),
        "row": raw_meta.get("Row", ""),
        "no_bands": _safe_int(raw_meta, "NoOfBands", 4),
        "band_numbers": raw_meta.get("BandNumbers", "2345"),
        "bits_per_pixel": _safe_int(raw_meta, "BitsPerPixel", 10),
        "map_projection": raw_meta.get("MapProjection", ""),
        "datum": raw_meta.get("Datum", ""),
        "zone_no": raw_meta.get("ZoneNo", ""),
        "processing_level": raw_meta.get("ProcessingLevel", ""),
        "resolution_along": _safe_float(raw_meta, "OutputResolutionAlong", 24.0),
        "resolution_across": _safe_float(raw_meta, "OutputResolutionAcross", 24.0),
        # Corner coordinates (product extent)
        "prod_ul_lat": _safe_float(raw_meta, "ProdULLat"),
        "prod_ul_lon": _safe_float(raw_meta, "ProdULLon"),
        "prod_ur_lat": _safe_float(raw_meta, "ProdURLat"),
        "prod_ur_lon": _safe_float(raw_meta, "ProdURLon"),
        "prod_lr_lat": _safe_float(raw_meta, "ProdLRLat"),
        "prod_lr_lon": _safe_float(raw_meta, "ProdLRLon"),
        "prod_ll_lat": _safe_float(raw_meta, "ProdLLLat"),
        "prod_ll_lon": _safe_float(raw_meta, "ProdLLLon"),
        # Sun angles
        "sun_azimuth": _safe_float(raw_meta, "SunAziumthAtCenter"),
        "sun_elevation": _safe_float(raw_meta, "SunElevationAtCenter"),
    }


def validate_bands(band_paths: list[Path]) -> tuple[bool, str | None]:
    """
    Validate that all band files exist and share the same CRS, dimensions,
    transform, and dtype.

    Returns:
        (True, None)               on success
        (False, error_message)     on first failure found
    """
    # Check all files exist first before opening any
    for bp in band_paths:
        if not bp.exists():
            return False, f"Missing band file: {bp.name}"

    # Open all bands and compare against the first (reference) band
    datasets = []
    try:
        for bp in band_paths:
            datasets.append(rasterio.open(bp))

        ref = datasets[0]
        ref_name = band_paths[0].name

        for ds, bp in zip(datasets[1:], band_paths[1:]):
            # Check CRS
            if ds.crs != ref.crs:
                return False, (
                    f"{bp.name}: CRS mismatch - got {ds.crs}, "
                    f"expected {ref.crs} (from {ref_name})"
                )

            # Check dimensions
            if (ds.width, ds.height) != (ref.width, ref.height):
                return False, (
                    f"{bp.name}: dimension mismatch - got {ds.width}x{ds.height}, "
                    f"expected {ref.width}x{ref.height} (from {ref_name})"
                )

            # Check transform
            if ds.transform != ref.transform:
                return False, (
                    f"{bp.name}: geotransform mismatch with {ref_name}"
                )

            # Check dtype
            if ds.dtypes[0] != ref.dtypes[0]:
                return False, (
                    f"{bp.name}: dtype mismatch - got {ds.dtypes[0]}, "
                    f"expected {ref.dtypes[0]} (from {ref_name})"
                )

        return True, None

    finally:
        for ds in datasets:
            ds.close()


def merge_scene(scene_dir: Path, output_dir: Path) -> bool:
    """
    Merge 4 single-band GeoTIFFs into one 4-band GeoTIFF.
    Returns True if successful, False if skipped due to errors.
    """
    scene_name = scene_dir.name
    # Create a shorter scene ID for output filenames
    # e.g., "R2304JUL2026" from "R2304JUL2026078914009400059PSANSTUC00GTDF"
    scene_id = scene_name[:12]

    print(f"\n{'='*60}")
    print(f"Processing scene: {scene_name}")
    print(f"  Scene ID: {scene_id}")
    print(f"{'='*60}")

    # ── Step 1: Check band files exist ──────────────────────
    band_paths = [scene_dir / bf for bf in BAND_FILES]

    # ── Step 2: Validate band integrity ─────────────────────
    print("\n  [1/4] Validating band integrity...")
    is_valid, message = validate_bands(band_paths)

    if not is_valid:
        print(f"  ✗ FAILED: {message}")
        print(f"  -> Skipping scene {scene_id}")
        return False

    # Open reference once to capture profile details and print — avoids a second open later
    with rasterio.open(band_paths[0]) as ref:
        ref_crs = ref.crs
        ref_width, ref_height = ref.width, ref.height
        ref_dtype = ref.dtypes[0]
        ref_nodata = ref.nodata
        base_profile = ref.profile.copy()

    print(f"  ✓ CRS:        EPSG:{ref_crs.to_epsg()}")
    print(f"  ✓ Dimensions:  {ref_width} x {ref_height}")
    print(f"  ✓ Dtype:       {ref_dtype}")
    print(f"  ✓ NoData:      {ref_nodata}")
    print(f"  ✓ All 4 bands match - safe to merge")

    # ── Step 3: Parse metadata ──────────────────────────────
    print("\n  [2/4] Parsing BAND_META.txt...")
    meta_path = scene_dir / "BAND_META.txt"
    raw_meta = parse_band_meta(meta_path)
    scene_meta = extract_scene_metadata(raw_meta)
    print(f"  ✓ Satellite:   {scene_meta['satellite']}")
    print(f"  ✓ Sensor:      {scene_meta['sensor']}")
    print(f"  ✓ Date:        {scene_meta['date_of_pass']}")
    print(f"  ✓ Center:      ({scene_meta['scene_center_lat']:.4f}N, "
          f"{scene_meta['scene_center_lon']:.4f}E)")

    # ── Step 4: Merge bands ─────────────────────────────────
    print("\n  [3/4] Merging 4 bands into single GeoTIFF...")
    output_dir.mkdir(parents=True, exist_ok=True)
    merged_path = output_dir / f"{scene_id}_merged.tif"

    # Build profile: preserve nodata from source, set 4-band output
    base_profile.update(
        count=4,
        driver="GTiff",
        compress="deflate",
        nodata=ref_nodata,   # Preserve nodata — prevents silent corruption
    )

    with rasterio.open(merged_path, "w", **base_profile) as dst:
        for band_idx, (bp, desc) in enumerate(
            zip(band_paths, BAND_DESCRIPTIONS), start=1
        ):
            with rasterio.open(bp) as src:
                # Copy block-by-block to avoid loading the full ~110MB band into RAM
                for _, window in src.block_windows(1):
                    dst.write(src.read(1, window=window), band_idx, window=window)

                # Read a small sample for stats (first block only — avoids full reload)
                first_window = next(iter(w for _, w in src.block_windows(1)))
                sample = src.read(1, window=first_window)
                # Use actual band stats from the profile we already have
            dst.set_band_description(band_idx, desc)

            # Compute stats from full band for reporting (open once more, acceptable for 110MB)
            with rasterio.open(bp) as src:
                data = src.read(1)
            print(f"    Band {band_idx}: {desc} - "
                  f"min={np.min(data)}, max={np.max(data)}, "
                  f"mean={np.mean(data):.1f}")
            del data  # Free RAM immediately

    merged_size_mb = merged_path.stat().st_size / (1024 * 1024)
    print(f"\n  ✓ Merged file: {merged_path.name} ({merged_size_mb:.1f} MB)")

    # ── Step 5: Save sidecar metadata JSON ──────────────────
    print("\n  [4/4] Saving sidecar metadata...")
    meta_json_path = output_dir / f"{scene_id}_metadata.json"
    scene_meta["merged_file"] = str(merged_path.name)
    scene_meta["source_folder"] = scene_name

    with open(meta_json_path, "w") as f:
        json.dump(scene_meta, f, indent=2)

    print(f"  ✓ Metadata: {meta_json_path.name}")

    return True


def main():
    print("=" * 60)
    print("  Band Merger — Resourcesat-2 LISS-III")
    print("  Merges BAND2-5.tif -> single 4-band GeoTIFF")
    print("=" * 60)

    # Discover scenes
    scenes = discover_scene_folders(PROJECT_ROOT)
    if not scenes:
        sys.exit(1)

    print(f"\nFound {len(scenes)} scene(s):")
    for s in scenes:
        print(f"  • {s.name}")

    # Process each scene
    results = {"success": [], "failed": []}

    for scene_dir in scenes:
        success = merge_scene(scene_dir, OUTPUT_DIR)
        if success:
            results["success"].append(scene_dir.name)
        else:
            results["failed"].append(scene_dir.name)

    # ── Summary ─────────────────────────────────────────────
    print(f"\n{'='*60}")
    print("  MERGE SUMMARY")
    print(f"{'='*60}")
    print(f"  Total scenes:  {len(scenes)}")
    print(f"  ✓ Succeeded:   {len(results['success'])}")
    print(f"  ✗ Failed:      {len(results['failed'])}")

    if results["failed"]:
        print(f"\n  Failed scenes:")
        for name in results["failed"]:
            print(f"    • {name}")

    if results["success"]:
        print(f"\n  Output directory: {OUTPUT_DIR}")
        print(f"  Merged files:")
        for f in sorted(OUTPUT_DIR.glob("*_merged.tif")):
            size_mb = f.stat().st_size / (1024 * 1024)
            print(f"    • {f.name} ({size_mb:.1f} MB)")

    print()

    if results["failed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
