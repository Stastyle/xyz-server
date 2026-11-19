import os
import subprocess
import logging
from osgeo import gdal, osr

logger = logging.getLogger(__name__)

# Suppress GDAL's own error handler noise
gdal.UseExceptions()


def get_geotiff_info(filepath):
    """Extract geographic bounds (EPSG:4326) from a GeoTIFF."""
    ds = gdal.Open(filepath)
    if ds is None:
        raise ValueError(f"Cannot open GeoTIFF: {filepath}")

    gt = ds.GetGeoTransform()
    w = ds.RasterXSize
    h = ds.RasterYSize

    min_x = gt[0]
    max_y = gt[3]
    max_x = min_x + gt[1] * w
    min_y = max_y + gt[5] * h

    src_srs = osr.SpatialReference()
    src_srs.ImportFromWkt(ds.GetProjection())
    src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    dst_srs = osr.SpatialReference()
    dst_srs.ImportFromEPSG(4326)
    dst_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    ct = osr.CoordinateTransformation(src_srs, dst_srs)
    corners = [
        ct.TransformPoint(min_x, min_y),
        ct.TransformPoint(max_x, max_y),
        ct.TransformPoint(min_x, max_y),
        ct.TransformPoint(max_x, min_y),
    ]

    lons = [c[0] for c in corners]
    lats = [c[1] for c in corners]
    ds = None

    return {
        "west": min(lons),
        "south": min(lats),
        "east": max(lons),
        "north": max(lats),
    }


def _has_alpha(filepath):
    ds = gdal.Open(filepath)
    for i in range(1, ds.RasterCount + 1):
        if ds.GetRasterBand(i).GetColorInterpretation() == gdal.GCI_AlphaBand:
            ds = None
            return True
    ds = None
    return False


def generate_tiles(input_path, output_dir):
    """Reproject GeoTIFF to Web Mercator and generate XYZ tile pyramid."""
    os.makedirs(output_dir, exist_ok=True)

    reprojected = input_path + ".vrt"
    try:
        warp_cmd = [
            "gdalwarp",
            "-of", "VRT",
            "-t_srs", "EPSG:3857",
            "-r", "bilinear",
        ]
        if not _has_alpha(input_path):
            warp_cmd.append("-dstalpha")
        warp_cmd.extend([input_path, reprojected])

        logger.info("Reprojecting (VRT): %s", " ".join(warp_cmd))
        try:
            subprocess.run(warp_cmd, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            logger.error("gdalwarp failed! stderr: %s", e.stderr)
            raise

        tiles_cmd = [
            "gdal2tiles.py",
            "--xyz",
            "-p", "mercator",
            "-w", "none",
            "-r", "bilinear",
            "--processes=4",
            reprojected,
            output_dir,
        ]
        logger.info("Generating tiles: %s", " ".join(tiles_cmd))
        try:
            subprocess.run(tiles_cmd, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            logger.error("gdal2tiles failed! stderr: %s", e.stderr)
            raise

    finally:
        if os.path.exists(reprojected):
            os.remove(reprojected)

    zoom_levels = sorted(
        int(d) for d in os.listdir(output_dir) if d.isdigit()
    )

    return {
        "min_zoom": zoom_levels[0] if zoom_levels else 0,
        "max_zoom": zoom_levels[-1] if zoom_levels else 0,
    }
