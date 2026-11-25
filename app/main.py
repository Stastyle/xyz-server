import os
import uuid
import threading
import shutil
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .database import (
    init_db, insert_map, update_map_ready, update_map_error,
    get_all_maps, get_map, delete_map_record, get_setting, set_setting,
    update_map_name, update_map_project, get_project_maps,
    insert_project, get_all_projects, get_project, update_project_name,
    delete_project_record, get_or_create_default_project,
)
from .tile_generator import get_geotiff_info, generate_tiles
from .pdf_export import export_map_pdf

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DATA_DIR = os.environ.get("DATA_DIR", "./data")
UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
TILES_DIR = os.path.join(DATA_DIR, "tiles")

# Rendering an A0 page is heavy on memory, so only one export runs at a time.
_export_lock = threading.Lock()

app = FastAPI(title="XYZ Map Server")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup():
    os.makedirs(UPLOADS_DIR, exist_ok=True)
    os.makedirs(TILES_DIR, exist_ok=True)
    init_db()


# ── UI ──────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return FileResponse(
        Path(__file__).parent / "static" / "index.html",
        media_type="text/html",
    )


# ── Projects API ────────────────────────────────────────────────────

class ProjectBody(BaseModel):
    name: str


def _clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(400, "Name is required")
    return name


def _require_project(project_id: str):
    p = get_project(project_id)
    if not p:
        raise HTTPException(404, "Project not found")
    return p


@app.get("/api/projects")
def list_projects():
    return get_all_projects()


@app.post("/api/projects")
def create_project(body: ProjectBody):
    project_id = uuid.uuid4().hex[:8]
    insert_project(project_id, _clean_name(body.name), datetime.now(timezone.utc).isoformat())
    return get_project(project_id)


@app.get("/api/projects/{project_id}")
def get_project_detail(project_id: str):
    p = _require_project(project_id)
    p["maps"] = get_project_maps(project_id)
    return p


@app.patch("/api/projects/{project_id}")
def rename_project(project_id: str, body: ProjectBody):
    _require_project(project_id)
    update_project_name(project_id, _clean_name(body.name))
    return {"ok": True}


@app.delete("/api/projects/{project_id}")
def remove_project(project_id: str):
    """Delete a project together with all of its maps and tiles."""
    _require_project(project_id)
    for m in get_project_maps(project_id):
        _delete_map_files(m["id"])
        delete_map_record(m["id"])
    delete_project_record(project_id)
    return {"ok": True}


# ── Maps API ────────────────────────────────────────────────────────

class MapUpdate(BaseModel):
    name: Optional[str] = None
    project_id: Optional[str] = None


@app.post("/api/maps")
async def upload_map(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    name: str = Form(None),
    project_id: str = Form(None),
):
    if not file.filename.lower().endswith((".tif", ".tiff", ".geotiff")):
        raise HTTPException(400, "Only GeoTIFF files (.tif, .tiff) are supported")

    if project_id:
        _require_project(project_id)
    else:
        project_id = get_or_create_default_project()

    map_id = uuid.uuid4().hex[:8]
    display_name = name or Path(file.filename).stem
    upload_path = os.path.join(UPLOADS_DIR, f"{map_id}.tif")

    with open(upload_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    now = datetime.now(timezone.utc).isoformat()
    insert_map(map_id, display_name, file.filename, now, project_id)

    background_tasks.add_task(_process_map, map_id, upload_path)
    return {"id": map_id, "status": "processing"}


def _process_map(map_id: str, upload_path: str):
    """Background: reproject + tile generation."""
    try:
        logger.info("Processing map %s", map_id)
        bounds = get_geotiff_info(upload_path)
        output_dir = os.path.join(TILES_DIR, map_id)
        zoom = generate_tiles(upload_path, output_dir)
        update_map_ready(map_id, bounds, zoom["min_zoom"], zoom["max_zoom"])
        logger.info("Map %s ready (zoom %d-%d)", map_id, zoom["min_zoom"], zoom["max_zoom"])
    except Exception as e:
        logger.exception("Failed to process map %s", map_id)
        update_map_error(map_id, str(e))


def _delete_map_files(map_id: str):
    upload_path = os.path.join(UPLOADS_DIR, f"{map_id}.tif")
    tiles_path = os.path.join(TILES_DIR, map_id)
    if os.path.exists(upload_path):
        os.remove(upload_path)
    if os.path.exists(tiles_path):
        shutil.rmtree(tiles_path)


@app.get("/api/maps")
def list_maps():
    return get_all_maps()


@app.get("/api/maps/{map_id}")
def get_map_detail(map_id: str):
    m = get_map(map_id)
    if not m:
        raise HTTPException(404, "Map not found")
    return m


@app.patch("/api/maps/{map_id}")
def update_map(map_id: str, body: MapUpdate):
    """Rename a map and/or move it to another project."""
    m = get_map(map_id)
    if not m:
        raise HTTPException(404, "Map not found")
    if body.name is not None:
        update_map_name(map_id, _clean_name(body.name))
    if body.project_id is not None:
        _require_project(body.project_id)
        update_map_project(map_id, body.project_id)
    return {"ok": True}


@app.delete("/api/maps/{map_id}")
def remove_map(map_id: str):
    m = get_map(map_id)
    if not m:
        raise HTTPException(404, "Map not found")
    _delete_map_files(map_id)
    delete_map_record(map_id)
    return {"ok": True}


# ── Tiles ───────────────────────────────────────────────────────────

@app.get("/tiles/{map_id}/{z}/{x}/{y}.png")
def serve_tile(map_id: str, z: int, x: int, y: int):
    tile_path = os.path.join(TILES_DIR, map_id, str(z), str(x), f"{y}.png")
    if not os.path.isfile(tile_path):
        raise HTTPException(404, "Tile not found")
    return FileResponse(tile_path, media_type="image/png")


@app.get("/tiles/{map_id}/export.pdf")
def export_map(map_id: str):
    """The whole map as a single A0 page with a north arrow.

    Lives under /tiles/<map id>/ so the link is as public as the tiles themselves.
    """
    m = get_map(map_id)
    if not m:
        raise HTTPException(404, "Map not found")
    if m["status"] != "ready":
        raise HTTPException(409, "Map is not ready yet")

    pdf_path = os.path.join(TILES_DIR, map_id, "export.pdf")   # removed together with the tiles
    with _export_lock:
        if not os.path.isfile(pdf_path):       # rendered once, then served from disk
            upload_path = os.path.join(UPLOADS_DIR, f"{map_id}.tif")
            if not os.path.isfile(upload_path):
                raise HTTPException(404, "The original GeoTIFF is no longer on the server")
            tmp_path = pdf_path + ".tmp"
            try:
                export_map_pdf(upload_path, tmp_path)
                os.replace(tmp_path, pdf_path)
            except Exception:
                logger.exception("PDF export failed for map %s", map_id)
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                raise HTTPException(500, "PDF export failed")

    return FileResponse(pdf_path, media_type="application/pdf", filename=f"{m['name']}.pdf",
                        content_disposition_type="inline")


# ── Settings ────────────────────────────────────────────────────────

class SettingsUpdate(BaseModel):
    domain: str


@app.get("/api/settings")
def read_settings():
    return {"domain": get_setting("domain", "")}


@app.put("/api/settings")
def save_settings(body: SettingsUpdate):
    domain = body.domain.rstrip("/")
    set_setting("domain", domain)
    return {"domain": domain}
