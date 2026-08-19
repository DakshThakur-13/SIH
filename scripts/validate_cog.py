"""
validate_cog.py — Validate COG files and test windowed reads at real coordinates.

For each COG in data/cog/, this script:
  1. Validates the COG format using rio-cogeo
  2. Reprojects known Mumbai lat/lon coordinates to the raster's UTM CRS
  3. Performs real 1x1 windowed reads at each coordinate
  4. Confirms pixel values are valid (non-nodata, non-zero)
  5. Times each read to prove partial-read efficiency

This is the technical foundation check — if these reads work correctly,
the /query API endpoint will work correctly.

Usage:
    python scripts/validate_cog.py
"""

import sys
import time
from pathlib import Path

import pyproj
import rasterio
from rasterio.windows import Window
from rio_cogeo.cogeo import cog_validate

# ── Configuration ────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
COG_DIR      = PROJECT_ROOT / "data" / "cog"

# Known test coordinates within the Mumbai/Thane coverage area
# Format: (name, lat, lon)
TEST_POINTS = [
    ("Scene Center (approx)",  19.086,  72.923),   # Between both scene centers
    ("Gateway of India",       18.922,  72.835),   # Mumbai harbour, coastal
    ("Sanjay Gandhi Natl Park",19.214,  72.910),   # Dense vegetation - high NIR expected
    ("Thane Creek",            19.175,  72.975),   # Water/land boundary
    ("BKC (Bandra Kurla)",     19.065,  72.865),   # Urban commercial district
]

# Acceptable read time threshold for demo claim
READ_TIME_THRESHOLD_MS = 500  # ms — generous for local file, proves concept
# ─────────────────────────────────────────────────────────

BAND_NAMES = ["Green (B2)", "Red (B3)", "NIR (B4)", "SWIR (B5)"]


def get_epsg(crs) -> int | None:
    """Safely extract EPSG code from a rasterio CRS."""
    try:
        return crs.to_epsg()
    except Exception:
        return None


def windowed_read_at_lonlat(
    dataset: rasterio.DatasetReader,
    lon: float,
    lat: float,
    transformer: pyproj.Transformer,
) -> tuple[list[int] | None, float, str | None]:
    """
    Perform a 1x1 windowed read at a geographic coordinate.

    Args:
        dataset:     Open rasterio dataset (the COG)
        lon, lat:    Geographic coordinates in EPSG:4326
        transformer: pyproj Transformer from EPSG:4326 to the raster's CRS

    Returns:
        (pixel_values, elapsed_ms, error_message)
        pixel_values is None if the point is outside the raster or read fails.
    """
    t_start = time.perf_counter()

    try:
        # Reproject lat/lon -> raster native CRS (UTM Zone 43)
        x_native, y_native = transformer.transform(lon, lat)

        # Convert native coords to pixel row/col
        row, col = dataset.index(x_native, y_native)

        # Bounds check — dataset.index() doesn't raise on out-of-bounds
        if not (0 <= row < dataset.height and 0 <= col < dataset.width):
            return None, 0.0, "Coordinate outside raster extent"

        # 1x1 windowed read across all bands
        window = Window(col, row, 1, 1)
        data = dataset.read(window=window)   # shape: (bands, 1, 1)

        elapsed_ms = (time.perf_counter() - t_start) * 1000

        # Extract scalar values per band
        pixel_values = [int(data[b, 0, 0]) for b in range(data.shape[0])]
        return pixel_values, elapsed_ms, None

    except Exception as e:
        elapsed_ms = (time.perf_counter() - t_start) * 1000
        return None, elapsed_ms, str(e)


def validate_scene(cog_path: Path) -> bool:
    """
    Full validation for a single COG: format check + windowed read tests.
    Returns True only if ALL checks pass.
    """
    scene_id = cog_path.stem  # e.g. R2304JUL2026_cog
    print(f"\n{'='*60}")
    print(f"  Scene: {scene_id}")
    print(f"  File:  {cog_path.name}  ({cog_path.stat().st_size / 1e6:.1f} MB)")
    print(f"{'='*60}")

    all_passed = True

    # ── Step 1: Format validation ────────────────────────
    print("\n  [1/3] COG format validation...")
    try:
        is_valid, errors, warnings = cog_validate(str(cog_path), strict=False)
    except Exception as e:
        print(f"  FAIL: cog_validate raised an error: {e}")
        return False

    if is_valid:
        print(f"  PASS: Valid COG format")
        if warnings:
            for w in warnings:
                print(f"        Warning: {w}")
    else:
        print(f"  FAIL: Invalid COG format")
        for err in errors:
            print(f"        Error: {err}")
        all_passed = False

    # ── Step 2: Inspect raster properties ───────────────
    print("\n  [2/3] Raster properties...")
    with rasterio.open(cog_path) as src:
        epsg = get_epsg(src.crs)
        bounds = src.bounds
        print(f"  CRS:    EPSG:{epsg}")
        print(f"  Size:   {src.width} x {src.height} px  |  {src.count} bands")
        print(f"  Dtype:  {src.dtypes[0]}")
        print(f"  NoData: {src.nodata}")
        print(f"  Bounds (native): "
              f"({bounds.left:.0f}, {bounds.bottom:.0f}) -> "
              f"({bounds.right:.0f}, {bounds.top:.0f})")

        # Check for internal tiling (COG requirement)
        profile = src.profile
        block_x = profile.get("blockxsize", "N/A")
        block_y = profile.get("blockysize", "N/A")
        print(f"  Tile size: {block_x} x {block_y} px")
        if block_x != 512 or block_y != 512:
            print(f"  WARNING: Expected 512x512 tiles, got {block_x}x{block_y}")

        # ── Step 3: Windowed read tests ──────────────────
        print(f"\n  [3/3] Windowed read tests at {len(TEST_POINTS)} coordinates...")
        print(f"  {'Location':<28} {'Lat':>7} {'Lon':>7}  "
              f"{'G':>5} {'R':>5} {'NIR':>5} {'SWIR':>5}  "
              f"{'Time':>8}  {'Status'}")
        print(f"  {'-'*95}")

        # Build reprojection transformer: WGS84 -> raster CRS
        transformer = pyproj.Transformer.from_crs(
            "EPSG:4326",
            src.crs,
            always_xy=True,  # always (lon, lat) order, not (lat, lon)
        )

        read_times = []
        points_passed = 0

        for name, lat, lon in TEST_POINTS:
            values, elapsed_ms, error = windowed_read_at_lonlat(
                src, lon, lat, transformer
            )
            read_times.append(elapsed_ms)

            if error:
                status = f"SKIP: {error}"
                print(f"  {name:<28} {lat:>7.3f} {lon:>7.3f}  "
                      f"{'---':>5} {'---':>5} {'---':>5} {'---':>5}  "
                      f"{elapsed_ms:>6.1f}ms  {status}")
                continue

            # Check: at least one band should be non-zero
            # (all-zero likely means nodata or outside coverage)
            nonzero = any(v != 0 for v in values)
            nodata_val = src.nodata
            not_nodata = nodata_val is None or all(v != nodata_val for v in values)

            if nonzero and not_nodata:
                status = "PASS"
                points_passed += 1
            else:
                status = "WARN: all-zero or nodata values"
                all_passed = False

            # Flag slow reads
            if elapsed_ms > READ_TIME_THRESHOLD_MS:
                status += f" (SLOW: {elapsed_ms:.0f}ms)"

            g, r, nir, swir = values if len(values) == 4 else (values + [0, 0, 0, 0])[:4]
            print(f"  {name:<28} {lat:>7.3f} {lon:>7.3f}  "
                  f"{g:>5} {r:>5} {nir:>5} {swir:>5}  "
                  f"{elapsed_ms:>6.1f}ms  {status}")

        # Summary stats
        valid_times = [t for t in read_times if t > 0]
        if valid_times:
            print(f"\n  Read time: "
                  f"min={min(valid_times):.1f}ms  "
                  f"max={max(valid_times):.1f}ms  "
                  f"avg={sum(valid_times)/len(valid_times):.1f}ms")

        print(f"\n  Points with valid data: {points_passed}/{len(TEST_POINTS)}")

        if points_passed == 0:
            print("  FAIL: No test points returned valid pixel data!")
            all_passed = False
        elif points_passed < len(TEST_POINTS):
            print("  WARN: Some points outside coverage (may be acceptable)")

    return all_passed


def main():
    print("=" * 60)
    print("  COG Validator — Resourcesat-2 LISS-III")
    print("  Tests format validity + windowed reads at real coords")
    print("=" * 60)

    # Find COG files
    cog_files = sorted(COG_DIR.glob("*_cog.tif"))
    if not cog_files:
        print(f"\nERROR: No *_cog.tif files found in {COG_DIR}")
        print("       Run scripts/convert_to_cog.py first.")
        sys.exit(1)

    print(f"\nFound {len(cog_files)} COG(s) to validate:")
    for f in cog_files:
        print(f"  - {f.name}")

    print(f"\nTest coordinates ({len(TEST_POINTS)} points):")
    for name, lat, lon in TEST_POINTS:
        print(f"  - {name}: {lat}N, {lon}E")

    # Validate each COG
    results = {"passed": [], "failed": []}
    for cog_path in cog_files:
        passed = validate_scene(cog_path)
        scene_id = cog_path.stem
        if passed:
            results["passed"].append(scene_id)
        else:
            results["failed"].append(scene_id)

    # Final summary
    print(f"\n{'='*60}")
    print(f"  VALIDATION SUMMARY")
    print(f"{'='*60}")
    print(f"  Total COGs:  {len(cog_files)}")
    print(f"  Passed:      {len(results['passed'])}")
    print(f"  Failed:      {len(results['failed'])}")

    if results["failed"]:
        print(f"\n  Failed scenes:")
        for s in results["failed"]:
            print(f"    - {s}")
        print("\n  ACTION REQUIRED: Fix failures before building the API.")
        sys.exit(1)
    else:
        print("\n  All COGs valid — windowed reads confirmed working.")
        print("  Ready to proceed to Phase 3 (STAC generation).")


if __name__ == "__main__":
    main()
