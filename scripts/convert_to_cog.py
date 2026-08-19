"""
convert_to_cog.py — Convert merged multi-band GeoTIFFs to Cloud-Optimized GeoTIFFs.

Reads each *_merged.tif from data/merged/, converts to COG using rio-cogeo
with deflate compression and 512x512 internal tiling, validates the output,
and writes to data/cog/.

COG features enabled:
  - Internal tiling (512x512) — enables efficient windowed/partial reads
  - Overview pyramids (2, 4, 8, 16) — enables fast rendering at any zoom
  - Deflate compression — lossless, ~40-60% size reduction
  - GDAL multi-threaded — uses all CPU cores

Usage:
    python scripts/convert_to_cog.py
"""

import sys
import time
from pathlib import Path

from rio_cogeo.cogeo import cog_translate, cog_validate
from rio_cogeo.profiles import cog_profiles

# ── Configuration ────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_DIR    = PROJECT_ROOT / "data" / "merged"
OUTPUT_DIR   = PROJECT_ROOT / "data" / "cog"

# GDAL config for maximum performance
GDAL_CONFIG = {
    "GDAL_NUM_THREADS": "ALL_CPUS",
    "GDAL_TIFF_INTERNAL_MASK": True,
    "GDAL_TIFF_OVR_BLOCKSIZE": "512",   # Match tile size for overview blocks
}

# COG profile: deflate (lossless), 512x512 tiles
COG_PROFILE = cog_profiles.get("deflate")
COG_PROFILE.update({"blockxsize": 512, "blockysize": 512})

# Overview levels — pass as integer (max level count in v7)
# 4 levels = 2x, 4x, 8x, 16x zoom-out, covers all Leaflet zoom levels
OVERVIEW_LEVEL = 4
# ─────────────────────────────────────────────────────────


def convert_to_cog(input_path: Path, output_path: Path) -> bool:
    """
    Convert a GeoTIFF to COG using rio-cogeo.
    Returns True on success, False on failure.
    """
    print(f"\n  Converting: {input_path.name}")
    print(f"  Output:     {output_path.name}")

    input_size_mb = input_path.stat().st_size / (1024 * 1024)
    print(f"  Input size: {input_size_mb:.1f} MB")

    t_start = time.time()

    try:
        cog_translate(
            str(input_path),             # source (positional in v7)
            str(output_path),            # dst_path (positional in v7)
            COG_PROFILE,                 # dst_kwargs
            config=GDAL_CONFIG,
            overview_level=OVERVIEW_LEVEL,      # int in v7: number of overview levels
            overview_resampling="average",
            in_memory=False,
            quiet=False,
        )
    except Exception as e:
        print(f"\n  ERROR during conversion: {e}")
        return False

    elapsed = time.time() - t_start
    output_size_mb = output_path.stat().st_size / (1024 * 1024)
    reduction = (1 - output_size_mb / input_size_mb) * 100

    print(f"\n  Done in {elapsed:.1f}s")
    print(f"  Output size: {output_size_mb:.1f} MB  ({reduction:.0f}% reduction)")
    return True


def validate_cog_file(cog_path: Path) -> bool:
    """
    Validate a COG file using rio-cogeo.
    Returns True if valid, False otherwise.
    """
    print(f"\n  Validating: {cog_path.name}")
    try:
        is_valid, errors, warnings = cog_validate(str(cog_path), strict=False)
    except Exception as e:
        print(f"  ERROR during validation: {e}")
        return False

    if is_valid:
        print(f"  VALID COG")
        if warnings:
            for w in warnings:
                print(f"    Warning: {w}")
    else:
        print(f"  INVALID COG")
        for err in errors:
            print(f"    Error: {err}")

    return is_valid


def main():
    print("=" * 60)
    print("  COG Converter — Resourcesat-2 LISS-III")
    print("  Converts merged GeoTIFFs -> Cloud-Optimized GeoTIFFs")
    print("=" * 60)

    # Find all merged GeoTIFFs
    merged_files = sorted(INPUT_DIR.glob("*_merged.tif"))
    if not merged_files:
        print(f"\nERROR: No *_merged.tif files found in {INPUT_DIR}")
        print("       Run scripts/merge_bands.py first.")
        sys.exit(1)

    print(f"\nFound {len(merged_files)} merged file(s) to convert:")
    for f in merged_files:
        size_mb = f.stat().st_size / (1024 * 1024)
        print(f"  - {f.name} ({size_mb:.1f} MB)")

    print(f"\nCOG settings:")
    print(f"  Tile size:    512 x 512 px")
    print(f"  Compression:  deflate (lossless)")
    print(f"  Overviews:    {OVERVIEW_LEVEL} levels (2x, 4x, 8x, 16x)")
    print(f"  Threads:      ALL_CPUS")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    results = {"success": [], "failed": [], "invalid": []}

    for merged_path in merged_files:
        # Derive output name: R2304JUL2026_merged.tif -> R2304JUL2026_cog.tif
        scene_id = merged_path.stem.replace("_merged", "")
        cog_path = OUTPUT_DIR / f"{scene_id}_cog.tif"

        print(f"\n{'='*60}")
        print(f"  Scene: {scene_id}")
        print(f"{'='*60}")

        # Step 1: Convert
        success = convert_to_cog(merged_path, cog_path)
        if not success:
            results["failed"].append(scene_id)
            continue

        # Step 2: Validate
        is_valid = validate_cog_file(cog_path)
        if is_valid:
            results["success"].append(scene_id)
        else:
            results["invalid"].append(scene_id)

    # Summary
    total = len(merged_files)
    print(f"\n{'='*60}")
    print(f"  COG CONVERSION SUMMARY")
    print(f"{'='*60}")
    print(f"  Total:          {total}")
    print(f"  Converted + Valid:   {len(results['success'])}")
    print(f"  Conversion failed:   {len(results['failed'])}")
    print(f"  Converted but invalid COG: {len(results['invalid'])}")

    if results["success"]:
        print(f"\n  Output COGs:")
        for f in sorted(OUTPUT_DIR.glob("*_cog.tif")):
            size_mb = f.stat().st_size / (1024 * 1024)
            print(f"    - {f.name} ({size_mb:.1f} MB)")

    if results["failed"] or results["invalid"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
