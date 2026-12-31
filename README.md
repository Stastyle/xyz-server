# XYZ Map Server

A small self-hosted server that turns GeoTIFF files (drone orthophotos, satellite images, scanned
maps) into **XYZ map tiles** you can load in QGIS, Leaflet, OpenLayers, Mapbox/MapLibre or any other
web map, with a web interface to organise maps into projects, preview them, and export a print-ready
**A0 PDF**.

Upload a `.tif`, wait for processing, and copy a URL like

```
https://maps.example.com/tiles/3f9a1c2e/{z}/{x}/{y}.png
```

into any app that takes an XYZ tile layer.

## Features

- **GeoTIFF → XYZ tiles.** Any projection GDAL understands is reprojected to Web Mercator
  (EPSG:3857) and cut into a PNG tile pyramid with transparency outside the image. Zoom levels are
  chosen automatically from the image resolution.
- **Projects.** Group maps into projects; rename maps and projects, move maps between projects,
  delete them (with their tiles). Each project card shows a thumbnail of its latest map.
- **Map viewer.** Open any map over a choice of basemaps, a street map (OpenStreetMap) or satellite
  imagery (Esri World Imagery), with an opacity slider and a scale bar. The choice is remembered in
  the browser. You can zoom up to three levels past the deepest tiles.
- **One-click tile URL.** Copy the `{z}/{x}/{y}` URL of a map. Set your public domain once in
  Settings and copied URLs are absolute.
- **A0 PDF export.** Every map gets a single-page A0 PDF with the whole map fitted to the page,
  orientation chosen by its shape, and a north arrow placed in the emptiest corner. It is built
  automatically in the background after processing, from the tiles, with a size cap (about 40 MB).
  The PDF has a public link next to the tiles.
- **Large uploads.** Files are streamed to disk, and the upload shows real progress.
- **Auto-deploy.** An optional script keeps a server in sync with the `main` branch
  (see [deploy/README.md](deploy/README.md)).

## Quick start

You need Docker with the Compose plugin.

```sh
git clone https://github.com/<owner>/xyz-server.git
cd xyz-server
docker compose up -d --build
```

Open <http://localhost:8123>, create a project, open it and drop a GeoTIFF on the upload area. When the map is marked ready, click **📋 Copy URL**
to get its tile URL.

Data (the SQLite database, uploaded files, tiles and PDFs) is kept in the `xyz-data` Docker volume,
so it survives rebuilds and updates.

### Using the tiles

- **QGIS:** Browser panel → XYZ Tiles → New Connection, paste the URL.
- **Leaflet:** `L.tileLayer('https://maps.example.com/tiles/<map id>/{z}/{x}/{y}.png').addTo(map)`
- **OpenLayers:** `new ol.source.XYZ({ url: 'https://maps.example.com/tiles/<map id>/{z}/{x}/{y}.png' })`

Tiles follow the XYZ (Google / OSM) scheme: `y` counts from the top. Requests outside a map's
extent return `404`. The server sends CORS headers that allow any origin, so tiles load from other
sites.

## Configuration

| What | Where | Default |
|---|---|---|
| Data directory (database, uploads, tiles) | `DATA_DIR` environment variable | `/data` in the container |
| Port | `docker-compose.yml` (`ports`) and the `uvicorn` command in the `Dockerfile` | `8123` |
| Public domain for copied tile URLs | Settings page in the UI (stored in the database) | empty: relative URLs |

The app also works under a sub-path (for example `https://example.com/maps/`) when the proxy strips
that prefix: the UI builds all its links relative to the address it was opened at.

### Behind a reverse proxy

To serve it over HTTPS on your own domain, put it behind a reverse proxy (Nginx, Caddy, Traefik,
Nginx Proxy Manager…) and point the proxy at port 8123. Allow large request bodies for uploads
(for Nginx: `client_max_body_size 0;`) and long timeouts. If the proxy runs in Docker, see
[`deploy/docker-compose.proxy.example.yml`](deploy/docker-compose.proxy.example.yml) to attach the
container to the proxy's network instead of publishing a port.

> [!WARNING]
> **There is no authentication.** Anyone who can open the web interface can upload, rename and
> delete maps and projects. Run it on a trusted network, or protect the UI and `/api/` with your
> proxy (an access list or basic auth). Tiles and PDFs are meant to be public: anyone who has a
> map's URL can load them.

## How it works

1. **Upload** (`POST /api/maps`): the file is streamed to `DATA_DIR/uploads/<id>.tif` and a
   background task starts.
2. **Bounds:** GDAL reads the georeferencing and computes the extent in WGS84.
3. **Tiles:** `gdalwarp` makes a virtual (VRT) Web Mercator copy with an alpha band, and
   `gdal2tiles.py --xyz` writes the pyramid to `DATA_DIR/tiles/<id>/{z}/{x}/{y}.png`.
4. **PDF:** the tiles at the deepest zoom that fits about 64 megapixels are stitched together,
   trimmed to the map, flattened on white and written as one JPEG inside a hand-written A0 PDF with a
   vector north arrow (`app/pdf_export.py`, no PDF library). The JPEG quality is lowered step by step
   until the file is under 40 MB. Only one export runs at a time, since A0 rendering is memory-heavy.
   On startup, the server builds the PDF of any ready map that has none.
5. The UI polls the project every 3 seconds while a map or PDF is processing.

A map that fails shows the GDAL error in the list. A failed PDF leaves the map usable and offers a
retry button.

## API

Interactive API docs are served at `/docs` (Swagger UI) and `/redoc`.

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/projects` | Projects, newest first, with map count and a cover map |
| `POST` | `/api/projects` | Create a project: `{"name": "..."}` |
| `GET` | `/api/projects/{id}` | A project with its maps (each with its PDF status) |
| `PATCH` | `/api/projects/{id}` | Rename: `{"name": "..."}` |
| `DELETE` | `/api/projects/{id}` | Delete a project with all its maps and tiles |
| `GET` | `/api/maps` | All maps |
| `POST` | `/api/maps` | Upload a GeoTIFF (multipart: `file`, optional `name`, `project_id`; without a project it goes to **General**) |
| `GET` | `/api/maps/{id}` | One map: status (`processing`, `ready`, `error`), bounds, zoom range |
| `PATCH` | `/api/maps/{id}` | Rename and/or move: `{"name": "...", "project_id": "..."}` |
| `DELETE` | `/api/maps/{id}` | Delete a map and its tiles |
| `POST` | `/api/maps/{id}/pdf` | Start (or retry) the PDF export |
| `GET` | `/tiles/{id}/{z}/{x}/{y}.png` | A tile |
| `GET` | `/tiles/{id}/export.pdf` | The map's A0 PDF |
| `GET` / `PUT` | `/api/settings` | Public domain for tile URLs: `{"domain": "https://..."}` |

Example: upload from the command line and get the map id back:

```sh
curl -F file=@orthophoto.tif -F name="Site A" http://localhost:8123/api/maps
# {"id":"3f9a1c2e","status":"processing"}
```

An upload without `project_id` goes to the default project, **General**, which is created on first
use.

## Project layout

```
app/
  main.py            FastAPI app: API, tile and PDF serving, background jobs
  database.py        SQLite (projects, maps, settings) and schema migration
  tile_generator.py  GDAL reprojection and tiling
  pdf_export.py      A0 PDF export from the tile pyramid
  static/index.html  The whole web interface (vanilla JS, Leaflet)
deploy/
  auto-update.sh     Pull-based auto-deploy from GitHub (cron)
  README.md          Server setup for auto-deploy
  docker-compose.proxy.example.yml
Dockerfile           Python deps built on python:3.12-slim, run on the GDAL image
docker-compose.yml
```

## Development

The easiest way to run it is Docker, which brings GDAL with it. Rebuild after changes:

```sh
docker compose up -d --build && docker compose logs -f
```

To run it without Docker you need GDAL 3.x with its Python bindings and NumPy, and
`gdal2tiles.py` on the `PATH`. Then:

```sh
pip install -r requirements.txt
DATA_DIR=./data uvicorn app.main:app --reload --port 8123
```

Database migrations run automatically on startup (`init_db` in `app/database.py`).

## License

[MIT](LICENSE)
