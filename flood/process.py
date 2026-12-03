import json
from pathlib import Path
from tempfile import TemporaryDirectory

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from shapely import box, get_coordinates, points

from .common import (BBOX, CRS, DRAINS, MANHOLES, PROCESSED, RAW, ROOT, SIZE, WGS84,
                     atomic_output, digest, paths, raster_worker, read_json, write_json)


def provenance():
    path = RAW / "provenance.json"
    return read_json(path) if path.exists() else {}


def study_area():
    path = RAW / "boundary/mumbai.geojson"
    if not path.exists():
        return gpd.GeoSeries([box(*BBOX)], crs=WGS84).to_crs(CRS).iloc[0], "provisional rectangle"
    shape = read_geo(path, {"Polygon", "MultiPolygon"}).to_crs(CRS).union_all()
    if not shape.is_valid or not box(*BBOX).intersects(gpd.GeoSeries([shape], crs=CRS).to_crs(WGS84).iloc[0]):
        raise ValueError("Boundary must be valid and overlap the study region")
    return shape, "supplied boundary"


def read_geo(path, allowed):
    frame = gpd.read_file(path)
    coordinates = get_coordinates(frame.geometry)
    if (frame.empty or frame.crs is None or frame.geometry.is_empty.any()
            or not frame.is_valid.all() or not np.isfinite(coordinates).all()
            or not set(frame.geom_type).issubset(allowed)):
        raise ValueError(f"Invalid, empty or unsupported geospatial data in {path.name}")
    return frame


def grid_for(area):
    x0, y0, x1, y1 = area.bounds
    rows = []
    for row in range(int(np.floor(y0 / SIZE)), int(np.ceil(y1 / SIZE))):
        for col in range(int(np.floor(x0 / SIZE)), int(np.ceil(x1 / SIZE))):
            tile = box(col * SIZE, row * SIZE, (col + 1) * SIZE, (row + 1) * SIZE)
            geometry = tile.intersection(area)
            if geometry.area:
                if geometry.geom_type == "GeometryCollection":
                    geometry = gpd.GeoSeries([piece for piece in geometry.geoms if piece.area]).union_all()
                rows.append((f"43N_{col}_{row}", row, col, geometry.area, geometry))
    return gpd.GeoDataFrame(rows, columns=["cell_id", "row", "col", "area_m2", "geometry"],
                            geometry="geometry", crs=CRS)


def read_drainage():
    drains = read_geo(DRAINS, {"LineString", "MultiLineString"})
    holes = read_geo(MANHOLES, {"Point"})
    for frame in [drains, holes]:
        if frame.crs.to_epsg() != 4326 or not frame.OBJECTID.is_unique:
            raise ValueError("Expected EPSG:4326 drainage and unique OBJECTID")
    return drains.to_crs(CRS), holes.to_crs(CRS)


def drainage_features(grid, drains, holes, area):
    center = grid.representative_point()
    (center_positions, _), distance = drains.sindex.nearest(center, return_all=False, return_distance=True)
    distance = pd.Series(distance, index=center_positions).reindex(grid.index).to_numpy()
    lengths = np.zeros(len(grid))
    counts = np.zeros(len(grid))
    clipped = gpd.clip(drains, area, keep_geom_type=True)
    for cell_index, line_index in zip(*clipped.sindex.query(grid.geometry, predicate="intersects")):
        cell = grid.geometry.iloc[cell_index]
        portion = cell.intersection(clipped.geometry.iloc[line_index])
        # Assign any segment running exactly along a shared grid edge once.
        exclusive = portion.difference(cell.boundary)
        edge = portion.intersection(cell.boundary)
        for part in getattr(edge, "geoms", [edge]):
            if part.length:
                owner = min(grid.sindex.query(part.interpolate(.5, normalized=True), predicate="intersects"))
                if owner == cell_index:
                    lengths[cell_index] += part.length
        lengths[cell_index] += exclusive.length
    # Use one deterministic owner for points on shared edges.
    matches = {}
    for hole_index, cell_index in zip(*grid.sindex.query(holes.geometry, predicate="intersects")):
        matches[hole_index] = min(cell_index, matches.get(hole_index, cell_index))
    for cell_index in matches.values():
        counts[cell_index] += 1
    grid["drain_distance_m"] = distance
    grid["drain_density_km_km2"] = lengths * 1000 / grid.area_m2
    grid["manholes_per_km2"] = counts * 1e6 / grid.area_m2
    return clipped, holes.iloc[sorted(matches)]


def terrain_features(grid, pixels, meta):
    x, y, dx, dy = meta["analysis_affine"]
    grad_y, grad_x = np.gradient(pixels, dy, dx)
    slope = np.degrees(np.arctan(np.hypot(grad_x, grad_y)))
    elevations, slopes, relief, coverage = [], [], [], []
    for cell in grid.geometry:
        west, south, east, north = cell.bounds
        rr = np.arange(max(0, int(np.floor((y - north) / dy))),
                       min(pixels.shape[0], int(np.ceil((y - south) / dy))))
        cc = np.arange(max(0, int(np.floor((west - x) / dx))),
                       min(pixels.shape[1], int(np.ceil((east - x) / dx))))
        cols, rows = np.meshgrid(cc, rr)
        inside = cell.covers(points(x + (cols.ravel() + .5) * dx, y - (rows.ravel() + .5) * dy))
        indexes = rows.ravel()[inside], cols.ravel()[inside]
        values = pixels[indexes]
        local_slope = slope[indexes]
        values = values[np.isfinite(values)]
        local_slope = local_slope[np.isfinite(local_slope)]
        elevations.append(float(values.mean()) if len(values) else np.nan)
        relief.append(float(np.ptp(values)) if len(values) else np.nan)
        slopes.append(float(local_slope.mean()) if len(local_slope) else np.nan)
        coverage.append(min(1., len(values) * dx * dy / cell.area))
    grid["elevation_m"] = elevations
    grid["slope_deg"] = slopes
    grid["relief_m"] = relief
    grid["dem_coverage_estimate"] = coverage
    return slope


def rain_table(grid, bundle, metadata):
    center = grid.representative_point()
    lon, lat = Transformer.from_crs(CRS, WGS84, always_xy=True).transform(center.x, center.y)
    x = np.abs(bundle["lon"][:, None] - lon).argmin(axis=0)
    y = np.abs(bundle["lat"][:, None] - lat).argmin(axis=0)
    if (np.abs(bundle["lon"][x] - lon) > .05001).any() or (np.abs(bundle["lat"][y] - lat) > .05001).any():
        raise ValueError("Study grid extends beyond the extracted IMERG coordinates")
    info = list(metadata.values())
    ends = pd.to_datetime([item["end_exclusive_utc"] for item in info], utc=True)
    if ends.duplicated().any() or len({item["version"] for item in info}) != 1:
        raise ValueError("Duplicate IMERG time or mixed production versions")
    out = pd.DataFrame({"native_lon": bundle["lon"][x], "native_lat": bundle["lat"][y],
                        "cell_id": grid.cell_id, "native_index": x * len(bundle["lat"]) + y})
    native = out.drop_duplicates("native_index").sort_values("native_index")
    indices = native.native_index.to_numpy()
    rate = bundle["rain"][:, indices // len(bundle["lat"]), indices % len(bundle["lat"])]
    table = pd.DataFrame({"end_utc": np.repeat(ends, len(indices)),
                          "native_index": np.tile(indices, len(ends)),
                          "available_utc": pd.to_datetime(np.repeat([item["generated_utc"] for item in info], len(indices)), utc=True),
                          "rate_mm_h": rate.ravel(), "rain_30m_mm": rate.ravel() * .5})
    return table.sort_values(["end_utc", "native_index"]), out


def process():
    rainfall, dem = paths()
    area, boundary_status = study_area()
    grid = grid_for(area)
    drains, holes = drainage_features(grid, *read_drainage(), area)
    with TemporaryDirectory() as directory:
        filename = Path(directory) / "raster_inputs.npz"
        raster_worker("extract", filename, dem, *rainfall)
        with np.load(filename) as bundle:
            metadata = json.loads(bundle["metadata"].item())
            slope = terrain_features(grid, bundle["dem"], metadata["terrain"])
            rain, mapping = rain_table(grid, bundle, metadata["rainfall"])
    PROCESSED.mkdir(parents=True, exist_ok=True)
    grid_path = PROCESSED / "grid.parquet"
    atomic_output(grid_path, grid.to_parquet)
    for name, table in [("drains", drains[["geometry"]]), ("manholes", holes[["geometry"]]),
                        ("rain", rain), ("rain_cells", mapping)]:
        atomic_output(PROCESSED / f"{name}.parquet", lambda output: table.to_parquet(output, index=False))
    atomic_output(PROCESSED / "slope.npz", lambda output: np.savez_compressed(
        output, slope_deg=slope, affine=metadata["terrain"]["analysis_affine"], crs=CRS))
    timestamps = rain.end_utc.drop_duplicates()
    half_hour = pd.Timedelta(minutes=30)
    breaks = timestamps.diff().gt(half_hour)
    coverage = [{"start_utc": (period.iloc[0] - half_hour).isoformat(),
                 "end_exclusive_utc": period.iloc[-1].isoformat(), "intervals": len(period)}
                for _, period in timestamps.groupby(breaks.cumsum())]
    metadata["rainfall"] = {"first_end_utc": timestamps.iloc[0].isoformat(),
                            "last_end_utc": timestamps.iloc[-1].isoformat(),
                            "intervals": len(timestamps), "gaps_over_30_min": int(breaks.sum()), "coverage": coverage,
                            "native_pixels": int(mapping.native_index.nunique()),
                            "version": next(iter(metadata["rainfall"].values()))["version"],
                            "availability": "generation time, a lower bound on actual retrieval",
                            "invalid_values": int(rain.rate_mm_h.isna().sum())}
    metadata["grid"] = {"crs": CRS, "origin": [0, 0], "size_m": SIZE, "boundary": boundary_status,
                        "count": len(grid), "shape": [int(grid.row.max() - grid.row.min() + 1),
                                                      int(grid.col.max() - grid.col.min() + 1)],
                        "sha256": digest(grid_path), "clip": "all positive-area cell intersections"}
    source_files = [dem, DRAINS, MANHOLES, *rainfall]
    boundary_file = RAW / "boundary/mumbai.geojson"
    if boundary_file.exists():
        source_files.append(boundary_file)
    if dem == PROCESSED / "copernicus_mumbai.tif":
        receipt = read_json(PROCESSED / "copernicus_mumbai.json")
        if receipt["mosaic_sha256"] != digest(dem):
            raise ValueError("Copernicus mosaic hash differs from its acquisition receipt")
        for name, evidence in receipt["sources"].items():
            tile = RAW / "terrain/copernicus" / name
            if digest(tile) != evidence["sha256"]:
                raise ValueError(f"Copernicus tile hash changed: {name}")
            source_files.append(tile)
        metadata["terrain"]["acquisition"] = receipt
        metadata["terrain"]["vertical_units"] = "m (EGM2008)"
    metadata["terrain"]["path"] = dem.relative_to(ROOT).as_posix()
    metadata["inputs"] = {path.relative_to(ROOT).as_posix(): digest(path) for path in source_files}
    metadata["outputs"] = {
        "grid.parquet": "Clipped grid geometry; terrain and drainage features, see data dictionary",
        "drains.parquet": "Storm-water lines clipped to the study boundary",
        "manholes.parquet": "Manholes intersecting the study boundary",
        "rain.parquet": "IMERG native pixel rates and half-hour depths with UTC interval end and generation",
        "rain_cells.parquet": "Cell representative-point to native IMERG coordinate lookup",
        "slope.npz": "Float slope degrees, affine [west,north,x resolution,y resolution] and projected CRS",
    }
    metadata["output_sha256"] = {name: digest(PROCESSED / name) for name in metadata["outputs"]}
    write_json(PROCESSED / "metadata.json", metadata)
    print(f"Processed {len(grid)} cells and {len(timestamps)} rainfall intervals")


if __name__ == "__main__":
    process()

