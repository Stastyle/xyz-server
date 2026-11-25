"""Export a map as a single-page A0 PDF with a north arrow.

The whole extent of the map is fitted inside the page. The image is assembled from the
XYZ tiles that already exist (the original GeoTIFF can be gigapixels with no overviews,
which takes tens of minutes to resample). The PDF is written by hand - one JPEG image plus
a few vector drawing operators - so no PDF library is needed.
"""
import math
import os
import logging

import numpy as np
from osgeo import gdal

logger = logging.getLogger(__name__)

gdal.UseExceptions()

MM = 72 / 25.4                    # PDF points per millimetre
A0_MM = (841.0, 1189.0)           # portrait
MARGIN_MM = 15.0
MAX_PIXELS = 64_000_000           # A0 at 150 dpi is ~35 MP; one zoom step quadruples the count
MAX_JPEG_BYTES = 40 * 1024 * 1024
JPEG_QUALITIES = (85, 75, 65, 50, 35)
COMPASS_RADIUS_MM = 42.0
COMPASS_INSET_MM = 8.0            # gap between the compass and the page frame
TILE = 256


def export_map_pdf(tiles_dir, bounds, min_zoom, max_zoom, output_path):
    """Render a map's tile pyramid (north up, Web Mercator) into an A0 PDF.

    `bounds` is (west, south, east, north) in degrees.
    """
    rgb, alpha = _mosaic(tiles_dir, bounds, min_zoom, max_zoom)
    px_h, px_w = alpha.shape

    # Page orientation follows the shape of the map.
    page_w, page_h = (A0_MM[1], A0_MM[0]) if px_w > px_h else A0_MM
    page_w, page_h = page_w * MM, page_h * MM
    margin = MARGIN_MM * MM
    frame_w, frame_h = page_w - 2 * margin, page_h - 2 * margin

    # Fit the whole map inside the frame, centred.
    scale = min(frame_w / px_w, frame_h / px_h)
    map_w, map_h = px_w * scale, px_h * scale
    map_x = margin + (frame_w - map_w) / 2
    map_y = margin + (frame_h - map_h) / 2

    cx, cy = _pick_compass_spot(alpha, (map_x, map_y, map_w, map_h),
                                (margin, margin, frame_w, frame_h))
    del alpha

    jpeg = _encode_jpeg(rgb)
    del rgb

    content = (
        f"q {map_w:.2f} 0 0 {map_h:.2f} {map_x:.2f} {map_y:.2f} cm /Im0 Do Q\n"
        + _compass_ops(cx, cy, COMPASS_RADIUS_MM * MM)
    ).encode("ascii")

    _write_pdf(output_path, page_w, page_h, jpeg, px_w, px_h, content)
    logger.info("PDF export: wrote %s (%dx%d px, %.1f MB)", output_path, px_w, px_h,
                os.path.getsize(output_path) / 1e6)


def _mosaic(tiles_dir, bounds, min_zoom, max_zoom):
    """Stitch the tiles covering `bounds` into (rgb[3,h,w] flattened on white, alpha[h,w])."""
    west, south, east, north = bounds

    def extent(z):
        n = TILE * 2 ** z

        def fx(lon):
            return (lon + 180) / 360 * n

        def fy(lat):
            return (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n

        return (math.floor(fx(west)), math.floor(fy(north)),
                math.ceil(fx(east)), math.ceil(fy(south)))

    # Deepest zoom whose image still fits the pixel budget.
    zoom = min_zoom
    for z in range(max_zoom, min_zoom - 1, -1):
        x0, y0, x1, y1 = extent(z)
        if (x1 - x0) * (y1 - y0) <= MAX_PIXELS:
            zoom = z
            break
    x0, y0, x1, y1 = extent(zoom)
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    if w * h > MAX_PIXELS * 4:
        raise ValueError("Map is too large to export even at its lowest zoom")
    logger.info("PDF export: stitching zoom %d, %dx%d px", zoom, w, h)

    rgb = np.full((3, h, w), 255, np.uint8)
    alpha = np.zeros((h, w), np.uint8)

    for tx in range(x0 // TILE, (x1 - 1) // TILE + 1):
        for ty in range(y0 // TILE, (y1 - 1) // TILE + 1):
            path = os.path.join(tiles_dir, str(zoom), str(tx), f"{ty}.png")
            if not os.path.isfile(path):
                continue
            tile = gdal.Open(path).ReadAsArray()
            if tile.ndim == 2:
                tile = tile[None]
            bands = tile.shape[0]
            a = tile[-1] if bands in (2, 4) else np.full(tile.shape[1:], 255, np.uint8)
            colour = tile[:3] if bands >= 3 else np.repeat(tile[:1], 3, axis=0)

            # Overlap between this tile and the canvas, in tile and in canvas coordinates.
            cx0, cy0 = max(tx * TILE, x0), max(ty * TILE, y0)
            cx1, cy1 = min((tx + 1) * TILE, x1), min((ty + 1) * TILE, y1)
            ts = (slice(cy0 - ty * TILE, cy1 - ty * TILE), slice(cx0 - tx * TILE, cx1 - tx * TILE))
            cs = (slice(cy0 - y0, cy1 - y0), slice(cx0 - x0, cx1 - x0))

            a = a[ts]
            a16 = a.astype(np.uint16)
            flat = (colour[(slice(None),) + ts].astype(np.uint16) * a16 + (255 - a16) * 255) // 255
            rgb[(slice(None),) + cs] = flat.astype(np.uint8)
            alpha[cs] = a

    # Trim to where the map actually is.
    rows = np.flatnonzero(alpha.any(axis=1))
    cols = np.flatnonzero(alpha.any(axis=0))
    if not rows.size:
        raise ValueError("No tiles found for this map")
    r0, r1, c0, c1 = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
    return rgb[:, r0:r1, c0:c1], alpha[r0:r1, c0:c1]


def _encode_jpeg(rgb):
    """JPEG bytes for rgb[3,h,w], lowering the quality until the size limit is met."""
    _, h, w = rgb.shape
    ds = gdal.GetDriverByName("MEM").Create("", w, h, 3, gdal.GDT_Byte)
    for i in range(3):
        ds.GetRasterBand(i + 1).WriteArray(np.ascontiguousarray(rgb[i]))

    path = f"/vsimem/export_{os.getpid()}_{id(ds)}.jpg"
    try:
        for quality in JPEG_QUALITIES:
            gdal.Translate(path, ds, format="JPEG", creationOptions=[f"QUALITY={quality}"])
            size = gdal.VSIStatL(path).size
            logger.info("PDF export: JPEG quality %d -> %.1f MB", quality, size / 1e6)
            if size <= MAX_JPEG_BYTES:
                break
        return _read_vsi(path)
    finally:
        for p in (path, path + ".aux.xml"):
            try:
                gdal.Unlink(p)
            except Exception:
                pass


def _pick_compass_spot(alpha, map_rect, frame_rect):
    """Return the centre (PDF points) of the page corner that has the least map in it."""
    map_x, map_y, map_w, map_h = map_rect
    fx, fy, fw, fh = frame_rect
    px_h, px_w = alpha.shape
    px_per_pt = px_w / map_w
    r = COMPASS_RADIUS_MM * MM
    d = COMPASS_INSET_MM * MM + r           # centre distance from the frame edges

    # Order = preference when several corners are equally empty.
    corners = [
        (fx + fw - d, fy + fh - d),   # top right
        (fx + d, fy + fh - d),        # top left
        (fx + fw - d, fy + d),        # bottom right
        (fx + d, fy + d),             # bottom left
    ]

    map_top = map_y + map_h           # PDF y grows upwards, image rows grow downwards
    best, best_cover = corners[0], None
    for cx, cy in corners:
        c0 = int(max(0, (cx - r - map_x) * px_per_pt))
        c1 = int(min(px_w, (cx + r - map_x) * px_per_pt))
        r0 = int(max(0, (map_top - (cy + r)) * px_per_pt))
        r1 = int(min(px_h, (map_top - (cy - r)) * px_per_pt))
        cover = 0
        if c1 > c0 and r1 > r0:
            cover = int(np.count_nonzero(alpha[r0:r1, c0:c1]))
        if best_cover is None or cover < best_cover:
            best, best_cover = (cx, cy), cover
    return best


def _compass_ops(cx, cy, r):
    """PDF drawing operators for a north arrow inside a white disc centred at (cx, cy)."""
    k = 0.5523 * r
    font = 0.30 * r
    ops = [
        "q",
        f"1 0 0 1 {cx:.2f} {cy:.2f} cm",
        # White disc with a dark outline - keeps the arrow readable even over imagery.
        f"1 g 0.1 G {r * 0.03:.2f} w",
        f"{r:.2f} 0 m",
        f"{r:.2f} {k:.2f} {k:.2f} {r:.2f} 0 {r:.2f} c",
        f"{-k:.2f} {r:.2f} {-r:.2f} {k:.2f} {-r:.2f} 0 c",
        f"{-r:.2f} {-k:.2f} {-k:.2f} {-r:.2f} 0 {-r:.2f} c",
        f"{k:.2f} {-r:.2f} {r:.2f} {-k:.2f} {r:.2f} 0 c",
        "b",
        # Arrow: left half solid, right half hollow.
        f"1 j {r * 0.02:.2f} w",
        f"0.1 g 0 {0.48 * r:.2f} m {-0.30 * r:.2f} {-0.62 * r:.2f} l 0 {-0.36 * r:.2f} l b",
        f"1 g 0 {0.48 * r:.2f} m {0.30 * r:.2f} {-0.62 * r:.2f} l 0 {-0.36 * r:.2f} l b",
        # "N" above the tip (Helvetica-Bold "N" is 0.722 em wide).
        f"0.1 g BT /F1 {font:.2f} Tf {-0.361 * font:.2f} {0.56 * r:.2f} Td (N) Tj ET",
        "Q",
        "",
    ]
    return "\n".join(ops)


def _read_vsi(path):
    size = gdal.VSIStatL(path).size
    f = gdal.VSIFOpenL(path, "rb")
    try:
        return bytes(gdal.VSIFReadL(1, size, f))
    finally:
        gdal.VSIFCloseL(f)


def _write_pdf(path, page_w, page_h, jpeg, img_w, img_h, content):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w:.2f} {page_h:.2f}] "
            "/Resources << /XObject << /Im0 5 0 R >> /Font << /F1 6 0 R >> >> "
            "/Contents 4 0 R >>"
        ).encode("ascii"),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        (
            f"<< /Type /XObject /Subtype /Image /Width {img_w} /Height {img_h} "
            "/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
            f"/Length {len(jpeg)} >>\nstream\n"
        ).encode("ascii") + jpeg + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    ]

    with open(path, "wb") as f:
        f.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, body in enumerate(objects, start=1):
            offsets.append(f.tell())
            f.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
        xref = f.tell()
        f.write(b"xref\n0 %d\n" % (len(objects) + 1))
        f.write(b"0000000000 65535 f \n")
        for off in offsets:
            f.write(b"%010d 00000 n \n" % off)
        f.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                % (len(objects) + 1, xref))
