"""Export a map as a single-page A0 PDF with a north arrow.

The whole extent of the map is fitted inside the page. The PDF is written by hand
(one JPEG image + a few vector drawing operators) so no PDF library is needed.
"""
import os
import logging

import numpy as np
from osgeo import gdal

logger = logging.getLogger(__name__)

gdal.UseExceptions()

MM = 72 / 25.4                    # PDF points per millimetre
A0_MM = (841.0, 1189.0)           # portrait
MARGIN_MM = 15.0
DPI = 150
COMPASS_RADIUS_MM = 42.0
COMPASS_INSET_MM = 8.0            # gap between the compass and the page frame
JPEG_QUALITY = 88


def export_map_pdf(input_path, output_path):
    """Render the GeoTIFF at `input_path` (north up, Web Mercator) into an A0 PDF."""
    # Native size of the map once reprojected - cheap, nothing is rendered yet.
    vrt = gdal.Warp("", input_path, format="VRT", dstSRS="EPSG:3857", dstAlpha=True)
    nat_w, nat_h = vrt.RasterXSize, vrt.RasterYSize
    vrt = None

    # Page orientation follows the shape of the map.
    page_w, page_h = (A0_MM[1], A0_MM[0]) if nat_w > nat_h else A0_MM
    page_w, page_h = page_w * MM, page_h * MM
    margin = MARGIN_MM * MM
    frame_w, frame_h = page_w - 2 * margin, page_h - 2 * margin

    # Fit the whole map inside the frame, centred.
    scale = min(frame_w / nat_w, frame_h / nat_h)
    map_w, map_h = nat_w * scale, nat_h * scale
    map_x = margin + (frame_w - map_w) / 2
    map_y = margin + (frame_h - map_h) / 2

    # Pixel size of the embedded image: print resolution, but never upsample the source.
    px_w = max(1, min(nat_w, round(map_w / 72 * DPI)))
    px_h = max(1, round(px_w * nat_h / nat_w))

    logger.info("PDF export: rendering %s at %dx%d px", input_path, px_w, px_h)
    ds = gdal.Warp(
        "", input_path, format="MEM", dstSRS="EPSG:3857", dstAlpha=True,
        width=px_w, height=px_h, resampleAlg="bilinear", multithread=True,
        outputType=gdal.GDT_Byte,
    )

    n = ds.RasterCount
    alpha = ds.GetRasterBand(n).ReadAsArray()
    colour_bands = [1, 2, 3] if n >= 4 else [1, 1, 1]

    # Flatten onto white (JPEG has no transparency).
    inv = (255 - alpha).astype(np.uint16) * 255
    for b in sorted(set(colour_bands)):
        band = ds.GetRasterBand(b)
        arr = band.ReadAsArray().astype(np.uint16)
        arr *= alpha
        arr += inv
        arr //= 255
        band.WriteArray(arr.astype(np.uint8))
    del inv, arr

    cx, cy = _pick_compass_spot(alpha, (map_x, map_y, map_w, map_h),
                                (margin, margin, frame_w, frame_h), page_h)
    del alpha

    jpeg_path = f"/vsimem/export_{os.getpid()}_{id(ds)}.jpg"
    try:
        gdal.Translate(jpeg_path, ds, format="JPEG", bandList=colour_bands,
                       creationOptions=[f"QUALITY={JPEG_QUALITY}"])
        ds = None
        jpeg = _read_vsi(jpeg_path)
    finally:
        for p in (jpeg_path, jpeg_path + ".aux.xml"):
            try:
                gdal.Unlink(p)
            except Exception:
                pass

    content = (
        f"q {map_w:.2f} 0 0 {map_h:.2f} {map_x:.2f} {map_y:.2f} cm /Im0 Do Q\n"
        + _compass_ops(cx, cy, COMPASS_RADIUS_MM * MM)
    ).encode("ascii")

    _write_pdf(output_path, page_w, page_h, jpeg, px_w, px_h, content)


def _pick_compass_spot(alpha, map_rect, frame_rect, page_h):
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
