"""
main.py — FastAPI application entry point.

Startup sequence:
  1. Load STAC catalog from data/stac/catalog.json into memory
  2. Discover and register COGs from data/cog/
  3. Mount routers: /collections, /items, /query
  4. Serve frontend at /map
  5. Expose interactive docs at /docs

Run with:
    uvicorn app.main:app --reload --port 8000
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.routers import collections, items, query
from app.services import raster_service, stac_service

# ── Paths ─────────────────────────────────────────────────────────────────────
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_FRONTEND_DIR = _PROJECT_ROOT / "frontend"


# ── Lifespan (startup / shutdown) ─────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Load catalog and COG registry on startup; clean up on shutdown."""
    print("\n[Startup] Loading STAC catalog...")
    stac_service.load_catalog()

    print("[Startup] Registering COG files...")
    raster_service.load_cogs()

    print("[Startup] Ready.\n")
    yield
    # Shutdown — nothing to explicitly close (rasterio files are opened per-read)
    print("[Shutdown] API stopped.")


# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Geospatial ETL Middleware Engine",
    description=(
        "Serves ISRO Bhuvan Resourcesat-2 LISS-III raster data as "
        "Cloud-Optimized GeoTIFFs (COG) with STAC metadata. "
        "The /query endpoint performs windowed partial reads — "
        "returning pixel values in <100ms without full-file downloads."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# ── CORS — allow the Leaflet frontend to call the API ─────────────────────────
# In production, restrict origins to your actual domain.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ───────────────────────────────────────────────────────────────────
app.include_router(collections.router)
app.include_router(items.router)
app.include_router(query.router)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Return 204 No Content to silence favicon 404 errors."""
    return Response(status_code=204)


def _serve_dashboard():
    index = _FRONTEND_DIR / "index.html"
    if not index.exists():
        return JSONResponse(
            status_code=404,
            content={"detail": "Frontend not built yet. index.html not found."},
        )
    return FileResponse(str(index))


@app.get("/", tags=["Frontend"], include_in_schema=False)
def serve_root():
    """Serve the telemetry dashboard at the application root."""
    return _serve_dashboard()


@app.get("/map", tags=["Frontend"], include_in_schema=False)
def serve_map():
    """Serve the telemetry dashboard on the legacy map route."""
    return _serve_dashboard()


@app.get("/health", tags=["Health"])
def health_check():
    """API health check — returns loaded scenes and status."""
    registry = raster_service.get_registry_info()
    return {
        "status":        "ok",
        "service":       "Geospatial ETL Middleware Engine",
        "version":       "0.1.0",
        "scenes_loaded": len(registry),
        "scenes":        registry,
        "docs":          "/docs",
        "map":           "/map",
    }


# ── Mount static assets (for any JS/CSS files alongside index.html) ───────────
if _FRONTEND_DIR.exists():
    app.mount(
        "/static",
        StaticFiles(directory=str(_FRONTEND_DIR)),
        name="static",
    )
