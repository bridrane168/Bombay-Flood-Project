"""Inspect native formats and extract the data used by the spatial pipeline."""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from .common import BBOX, write_json


def clean_text(value):
    return value.decode().strip() if isinstance(value, bytes) else str(value).strip()


def rain_file(path):
    import h5py

    with h5py.File(path) as file:
        header = dict(re.findall(r"([^;=\n]+)=([^;]*);", clean_text(file.attrs["FileHeader"])))
        start = datetime.fromisoformat(header["StartGranuleDateTime"])
        stop = datetime.fromisoformat(header["StopGranuleDateTime"])
        generation = datetime.fromisoformat(header["GenerationDateTime"])
        grid = file["Grid"]
        variable = grid["precipitation"]
        units = clean_text(variable.attrs["units"])
        dimensions = clean_text(variable.attrs["DimensionNames"])
        lon, lat = grid["lon"][:], grid["lat"][:]
        fill = float(variable.attrs["_FillValue"])
        end = start + timedelta(minutes=30)
        epoch = datetime(1980, 1, 6, tzinfo=timezone.utc)
        time_bounds = grid["time_bnds"][0]
        filename_match = re.search(r"\.(\d{8})-S(\d{6})-E\d{6}\.\d+\.(V07[A-Z])\.HDF5$", path.name)
        if (units != "mm/hr" or dimensions != "time,lon,lat"
                or variable.shape != (1, len(lon), len(lat))
                or header["DOI"] != "10.5067/GPM/IMERG/3B-HH/07"
                or not filename_match
                or filename_match.groups() != (start.strftime("%Y%m%d"), start.strftime("%H%M%S"), header["ProductVersion"])
                or not np.allclose(np.diff(lon), .1, atol=.00002)
                or not np.allclose(np.diff(lat), .1, atol=.00002)
                or not (float(lon[0]) - .05001 <= BBOX[0] <= BBOX[2] <= float(lon[-1]) + .05001)
                or not (float(lat[0]) - .05001 <= BBOX[1] <= BBOX[3] <= float(lat[-1]) + .05001)
                or not stop <= end <= stop + timedelta(seconds=1)
                or (epoch + timedelta(seconds=int(time_bounds[0]))) != start
                or (epoch + timedelta(seconds=int(time_bounds[1]))) != end):
            raise ValueError(f"Unexpected IMERG schema, coordinates or time in {path.name}")
        xs = np.flatnonzero((lon >= BBOX[0] - .2) & (lon <= BBOX[2] + .2))
        ys = np.flatnonzero((lat >= BBOX[1] - .2) & (lat <= BBOX[3] + .2))
        values = variable[0, xs[0]:xs[-1] + 1, ys[0]:ys[-1] + 1]
        valid = np.isfinite(values) & (values >= 0)
        info = {
            "format": "HDF5", "doi": header["DOI"], "version": header["ProductVersion"],
            "start_utc": start.isoformat(), "end_exclusive_utc": end.isoformat(),
            "generated_utc": generation.isoformat(), "crs": "WGS84 geographic lon/lat",
            "bounds": [round(float(lon[0]) - .05, 5), round(float(lat[0]) - .05, 5),
                       round(float(lon[-1]) + .05, 5), round(float(lat[-1]) + .05, 5)],
            "resolution_deg": .1, "units": units, "fill": fill,
            "schema": {name: list(item.shape) for name, item in grid.items() if hasattr(item, "shape")},
            "local_pixels": int(values.size), "invalid_local_pixels": int((~valid).sum()),
            "min_local_rate": float(values[valid].min()) if valid.any() else None,
            "max_local_rate": float(values[valid].max()) if valid.any() else None,
        }
        return info, lon[xs], lat[ys], np.where(valid, values, np.nan)


def dem_file(path):
    try:
        import rasterio
    except ImportError:
        rasterio = None

    if rasterio:
        from rasterio.warp import Resampling, calculate_default_transform, reproject

        with rasterio.open(path) as source:
            if source.count != 1 or source.crs is None:
                raise ValueError("Elevation GeoTIFF must have one georeferenced band")
            info = {"crs": source.crs.to_string(), "shape": [source.height, source.width],
                    "bounds": list(source.bounds), "resolution": list(source.res),
                    "nodata": source.nodata, "tags": source.tags(), "dtype": source.dtypes[0]}
            raster = source.read(1, masked=True).astype("float32").filled(np.nan)
            transform = source.transform
            if source.crs.to_epsg() != 32643 or transform.b or transform.d or transform.a <= 0 or transform.e >= 0:
                transform, width, height = calculate_default_transform(
                    source.crs, "EPSG:32643", source.width, source.height, *source.bounds)
                destination = np.full((height, width), np.nan, dtype=np.float32)
                reproject(raster, destination, src_transform=source.transform, src_crs=source.crs,
                          src_nodata=np.nan, dst_transform=transform, dst_crs="EPSG:32643",
                          dst_nodata=np.nan, resampling=Resampling.bilinear)
                raster = destination
            affine = [transform.c, transform.f, transform.a, -transform.e]
    else:
        import tifffile

        with tifffile.TiffFile(path) as file:
            page = file.pages[0]
            tags = file.geotiff_metadata or {}
            matrix = np.array(tags.get("ModelTransformation"))
            if matrix.shape != (4, 4) or tags.get("ProjectedCSTypeGeoKey") != 32643:
                raise ValueError("Use Rasterio for GeoTIFFs outside the supplied UTM affine format")
            if (matrix[0, 1] or matrix[1, 0] or matrix[0, 0] <= 0 or matrix[1, 1] >= 0
                    or tags.get("GTRasterTypeGeoKey") != 1 or len(page.shape) != 2):
                raise ValueError("Use Rasterio for rotated or non-area rasters")
            x, y, dx, dy = matrix[0, 3], matrix[1, 3], matrix[0, 0], -matrix[1, 1]
            nodata_tag = page.tags.get(42113)
            nodata = float(nodata_tag.value) if nodata_tag else None
            raster = page.asarray().astype("float32")
            if nodata is not None:
                raster[raster == nodata] = np.nan
            height, width = raster.shape
            affine = [x, y, dx, dy]
            info = {"crs": "EPSG:32643", "shape": [height, width],
                    "bounds": [x, y - height * dy, x + width * dx, y],
                    "resolution": [dx, dy], "nodata": nodata, "dtype": str(page.dtype),
                    "tags": {str(code): clean_text(page.tags[code].value)
                             for code in (270, 305, 306, 42112) if code in page.tags}}
    finite = np.isfinite(raster)
    if not finite.any():
        raise ValueError("DEM contains no usable elevations")
    raster[~finite] = np.nan
    if info["nodata"] is not None and not np.isfinite(info["nodata"]):
        info["nodata"] = str(info["nodata"])
    info.update(format="GeoTIFF", analysis_crs="EPSG:32643", analysis_affine=affine,
                finite_pixels=int(finite.sum()), missing_pixels=int((~finite).sum()),
                zero_pixels=int((raster == 0).sum()), min=float(np.nanmin(raster)),
                max=float(np.nanmax(raster)), vertical_units="assumed metres unless verified in provenance")
    return info, raster


def main():
    task, output = sys.argv[1:]
    first, *rest = json.load(sys.stdin)
    output = Path(output)
    dem_info, dem = dem_file(Path(first))
    metadata = {"terrain": dem_info, "rainfall": {}}
    if task == "inspect":
        for name in rest:
            metadata["rainfall"][name] = rain_file(Path(name))[0]
        write_json(output, metadata)
        return
    if task != "extract":
        raise ValueError(f"Unknown raster task {task}")
    extracted = [(name, rain_file(Path(name))) for name in rest]
    if not extracted:
        raise ValueError("No compatible IMERG archive files")
    _, (_, lon, lat, _) = extracted[0]
    for name, (info, x, y, _) in extracted:
        if not np.array_equal(x, lon) or not np.array_equal(y, lat):
            raise ValueError("IMERG grids changed between granules")
        metadata["rainfall"][name] = info
    np.savez_compressed(output, dem=dem, lon=lon, lat=lat,
                        rain=np.stack([entry[-1][-1] for entry in extracted]),
                        metadata=json.dumps(metadata, allow_nan=False))


if __name__ == "__main__":
    main()

