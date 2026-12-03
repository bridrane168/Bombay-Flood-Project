import argparse
from pathlib import Path, PureWindowsPath
import tempfile

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import from_wkt

from .common import (DRAINS, MANHOLES, RAW, REPORTS, ROOT, digest, paths,
                     raster_worker, read_json, write_json)


def vector_info(path):
    csv = path.suffix == ".csv"
    if csv:
        attributes = pd.read_csv(path)
        geometry = gpd.GeoSeries(from_wkt(attributes.pop("geometry_wkt").to_numpy(), on_invalid="ignore"))
        frame = gpd.GeoDataFrame(attributes, geometry=geometry, crs=4326)
    else:
        frame = gpd.read_file(path)
    fields = frame.drop(columns="geometry")
    numeric = fields.select_dtypes(include="number")
    ids = frame["OBJECTID"]
    return {
        "format": "CSV/WKT" if csv else "GeoJSON",
        "crs": "EPSG:4326 (inferred from export helper; WKT has no CRS)" if csv else str(frame.crs),
        "features": len(frame), "bounds": frame.total_bounds.tolist(),
        "geometry_types": frame.geom_type.value_counts().to_dict(),
        "empty_or_missing": int((frame.geometry.isna() | frame.geometry.is_empty).sum()),
        "invalid_geometry": int((~frame.geometry.is_valid).sum()),
        "schema": {col: str(dtype) for col, dtype in frame.dtypes.items()},
        "missing": fields.isna().sum().to_dict(),
        "blank_strings": {col: int(fields[col].astype(str).str.strip().eq("").sum())
                          for col in fields.select_dtypes(exclude="number")},
        "numeric_min": numeric.min().to_dict(), "numeric_max": numeric.max().to_dict(),
        "duplicate_object_ids": int(ids.duplicated().sum()), "zero_length": (
            int((frame.to_crs(32643).length == 0).sum()) if "CONDUIT_LE" in frame else None),
        "time_coverage": None, "nodata": "No export-level sentinel documented",
    }, frame


def inventory(output=REPORTS / "inventory.json"):
    rainfall, dem = paths()
    existing_rain = sorted((ROOT / "GPM_3IMERGHH_07").glob("*.HDF5"))
    local_dem = next((ROOT / "terrain").glob("*.tiff"))
    with tempfile.TemporaryDirectory() as directory:
        raster_result = Path(directory) / "headers.json"
        raster_worker("inspect", raster_result, dem, *rainfall)
        metadata = read_json(raster_result)
        terrain = {dem: metadata["terrain"]}
        inspection = list((RAW / "terrain/copernicus").glob("*.tif"))
        if dem != local_dem:
            inspection.append(local_dem)
        for item in inspection:
            raster_worker("inspect", raster_result, item)
            terrain[item] = read_json(raster_result)["terrain"]
    files = {}

    def record(path, metadata):
        key = path.relative_to(ROOT).as_posix()
        files[key] = {"origin": ("new raw source" if path.is_relative_to(RAW)
                                 else "generated derivative" if path.is_relative_to(ROOT / "data/processed")
                                 else "existing"),
                      "bytes": path.stat().st_size, "sha256": digest(path), **metadata}

    for key, item in metadata["rainfall"].items():
        record(Path(key), item)
    for path, item in terrain.items():
        record(path, item)
    comparisons = {}
    for geojson in [DRAINS, MANHOLES]:
        csv = geojson.with_suffix(".csv")
        info, vector = vector_info(geojson)
        csv_info, table = vector_info(csv)
        record(geojson, info)
        record(csv, csv_info)
        common = vector.set_index("OBJECTID").join(
            table.set_index("OBJECTID")[["geometry"]], how="inner", rsuffix="_csv")
        tolerance = np.array([left is not None and right is not None and left.equals_exact(right, .000001)
                              for left, right in zip(common.geometry, common.geometry_csv)])
        comparisons[geojson.stem] = {
            "shared_object_ids": len(common),
            "geometry_agrees_to_1e-6_degrees": int(tolerance.sum()),
        }

    for path in sorted(RAW.rglob("*")):
        if (path.is_file() and path.name != "README.md"
                and not any(part.startswith(".download-") for part in path.relative_to(RAW).parts)
                and path.relative_to(ROOT).as_posix() not in files):
            record(path, {"format": path.suffix or "unknown", "validation": "manifest only; apply input-specific validation"})
    ends = pd.DatetimeIndex([files[path.relative_to(ROOT).as_posix()]["end_exclusive_utc"] for path in existing_rain]).sort_values()
    continuity = {"first_start_utc": (ends[0] - pd.Timedelta(minutes=30)).isoformat(),
                  "last_end_exclusive_utc": ends[-1].isoformat(), "intervals": len(ends),
                  "missing_intervals": len(pd.date_range(ends[0], ends[-1], freq="30min").difference(ends)),
                  "duplicate_intervals": int(ends.duplicated().sum())}
    captured = ["index.html", "package.json", "package-lock.json", "README.md", ".env.example",
                "tsconfig.app.json", "tsconfig.json", "vite.config.ts", "Rainfall/download_rainfall.py",
                "drainaige_data/download_bmc_drainage.py", "src/App.tsx", "src/main.tsx",
                "src/vite-env.d.ts", "src/styles.css", "src/leaflet-theme.css", "src/types/index.ts",
                "src/data/demo.ts", "src/services/api.ts"]
    write_json(output, {"files": files, "existing_imerg_continuity": continuity,
                        "drainage_csv_geometry_check": comparisons,
                        "initial_non_dataset_inventory": captured,
                        "excluded_from_initial_listing": ["dist", "node_modules", "tsconfig.app.tsbuildinfo"],
                        "local_scope": "IMERG pixel quality checks cover a padded Mumbai window; no global pixel scan"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=REPORTS / "inventory.json")
    inventory(parser.parse_args().output)

