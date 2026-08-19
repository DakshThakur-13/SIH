# Geospatial ETL Middleware Engine

A proof-of-concept backend that converts siloed ISRO earth-observation raster data into a standardized, machine-queryable format (COG + STAC) and serves it efficiently over HTTP — without requiring consumers to download entire multi-gigabyte files.

## Architecture

```
Raw Satellite Data (.tif)
    │
    ▼
[Band Merge] → 4-band GeoTIFF
    │
    ▼
[COG Conversion] → Cloud-Optimized GeoTIFF (tiled, overviews, deflate)
    │
    ▼
[STAC Metadata] → Catalog → Collection → Items (JSON)
    │
    ▼
[FastAPI Backend]
    ├── GET /collections          → list STAC collections
    ├── GET /collections/{id}/items → list items in a collection
    ├── GET /items/{id}           → full STAC item metadata
    └── GET /query?lat=&lon=      → windowed pixel read (partial read, not full download)
    │
    ▼
[Leaflet.js Map] → click-to-query consumer
```

## Data Source

- **Satellite:** Resourcesat-2 (IRS-R2)
- **Sensor:** LISS-III (4 bands: Green, Red, NIR, SWIR)
- **Resolution:** 24m × 24m
- **Coverage:** Mumbai / Thane metropolitan region (~72°–73.8°E, ~18.3°–19.8°N)
- **Scenes:** 2 multi-temporal scenes (May 2026, July 2026)
- **Source:** ISRO Bhuvan (bhuvan.nrsc.gov.in), manually downloaded

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Place raw scene folders in project root (R23* directories with BAND2-5.tif)

# 3. Merge bands → multi-band GeoTIFF
python scripts/merge_bands.py

# 4. Convert to Cloud-Optimized GeoTIFF
python scripts/convert_to_cog.py

# 5. Validate COGs
python scripts/validate_cog.py

# 6. Generate STAC metadata
python scripts/generate_stac.py

# 7. Start the API server
uvicorn app.main:app --reload --port 8000

# 8. Open the map
# Open frontend/index.html in a browser, or visit http://localhost:8000/map
```

## Key Technical Claim

The `/query?lat=&lon=` endpoint performs a **windowed read** on Cloud-Optimized GeoTIFFs — fetching only a single tile block (~0.5 MB) instead of the full file (~440 MB per scene). This is an **~880× reduction** in data transferred, with response times under 100ms.

## Tech Stack

| Component | Technology |
|---|---|
| Language | Python 3.11+ |
| Raster I/O | rasterio, rio-cogeo |
| Metadata | pystac (STAC spec) |
| API | FastAPI + uvicorn |
| CRS | pyproj (UTM Zone 43 ↔ WGS84) |
| Frontend | Leaflet.js (single HTML page) |

## Project Structure

```
sih_geo/
├── data/
│   ├── merged/     # Intermediate: merged multi-band GeoTIFFs
│   ├── cog/        # Cloud-Optimized GeoTIFFs
│   └── stac/       # STAC catalog JSON
├── scripts/
│   ├── merge_bands.py      # Band merging with integrity checks
│   ├── convert_to_cog.py   # COG conversion
│   ├── validate_cog.py     # COG validation + windowed read tests
│   └── generate_stac.py    # STAC catalog generation
├── app/
│   ├── main.py             # FastAPI entry point
│   ├── routers/            # API endpoint handlers
│   └── services/           # Business logic (STAC loader, raster reader)
├── frontend/
│   └── index.html          # Leaflet.js map consumer
└── requirements.txt
```

## Roadmap

### Current State (v0.1 — Hackathon PoC)
- ✅ Single-source proof-of-concept with ISRO Bhuvan Resourcesat-2 LISS-III data
- ✅ COG conversion + STAC metadata for 2 scenes
- ✅ Windowed partial-read API proving efficiency claim
- ✅ Live map-based consumer

### Next Milestones
- 🔄 **MOSDAC Integration** — API access already requested, pending approval. Will add MOSDAC weather/climate rasters as a second data source.
- 🔄 **Bhoonidhi API Integration** — Requires gated approval from ISRO. Will enable programmatic access to high-resolution satellite imagery.

### Future Vision
- 🔮 Multi-source query-time fusion (query once, get data from Bhuvan + MOSDAC + Bhoonidhi)
- 🔮 Scheduled/automated ingestion connectors
- 🔮 Webhooks and event-driven triggers for new data arrivals
- 🔮 Cloud deployment with S3-backed COG serving
- 🔮 Authentication/authorization layer for enterprise consumers

## License

Prototype for SIH hackathon. Data sourced from ISRO Bhuvan under their usage terms.
