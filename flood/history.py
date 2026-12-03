"""Map BMC-registered locations and separately documented waterlogging reports."""

from collections import Counter

import geopandas as gpd
import numpy as np
import pandas as pd
from sklearn.neighbors import KDTree

from .common import PROCESSED, RAW, ROOT, WGS84, digest, read_json, write_json
from .gfs_archive import ARCHIVE as GFS_ARCHIVE

REGISTER = RAW / "historical/bmc_register.json"
REVIEW = ROOT / "data/historical-occurrences.json"
STORM_EVIDENCE = ROOT / "data/storm-evidence.json"
HISTORY = PROCESSED / "historical_waterlogging.json"
RADIUS_M = 500


def add_context(occurrences, rain, pixels):
    rain = rain.dropna(subset=["rain_30m_mm"])
    dates = (rain.end_utc - pd.Timedelta(seconds=1)).dt.tz_convert("Asia/Kolkata").dt.strftime("%Y-%m-%d")
    daily = rain.assign(date=dates).groupby(["date", "native_index"]).rain_30m_mm.agg(["sum", "size"])
    for row in occurrences:
        key = (row["date"], pixels[row["cell_id"]])
        if key in daily.index:
            depth, intervals = daily.loc[key]
            row["imerg_context"] = {"rain_mm": float(depth), "half_hours": int(intervals), "native_index": int(key[1])}


def matching_forecasts(report_dates, directory=GFS_ARCHIVE):
    """Keep one verified point forecast per exact hour on the local dates of reviewed reports."""
    matches = {}
    for path in sorted(directory.glob("*.json")):
        item = read_json(path)
        start, end, archived, initialized = (pd.Timestamp(item[key]) for key in (
            "start_utc", "end_utc", "archive_last_modified_utc", "initialized_utc"))
        date = start.tz_convert("Asia/Kolkata").strftime("%Y-%m-%d")
        if (date not in report_dates or end - start != pd.Timedelta(hours=1)
                or not initialized <= archived <= start or not np.isfinite(item["rain_mm"]) or item["rain_mm"] < 0):
            continue
        for source in item.get("source_fields", [item]):
            raw = directory / source["file"]
            if not raw.is_file() or digest(raw) != source["sha256"]:
                raise ValueError(f"NOAA GFS source field failed verification: {raw.name}")
        key = (start, item["latitude"], item["longitude"])
        if key not in matches or initialized > pd.Timestamp(matches[key]["initialized_utc"]):
            matches[key] = {**item, "receipt_file": path.name, "local_date": date}
    return [matches[key] for key in sorted(matches)]


def geographic_context(grid, report_cells):
    result = {}
    groups = {"reported": grid.cell_id.isin(report_cells), "other_grid": ~grid.cell_id.isin(report_cells)}
    for name, selected in groups.items():
        present = grid.loc[selected, ["elevation_m", "drain_density_km_km2"]].replace([np.inf, -np.inf], np.nan)
        result[name] = {"cells": len(present), **{
            key: {"cells_with_data": int(column.count()), "median": float(column.median()) if column.count() else None}
            for key, column in present.items()}}
    return result


def build():
    published = read_json(REGISTER.with_suffix(".source.json"))
    if published["sha256"] != digest(REGISTER):
        raise ValueError("Municipal register checksum mismatch")
    rows = pd.DataFrame(read_json(REGISTER)).rename(columns={
        "featureId": "site_id", "floodingSpotName": "name", "wardName": "ward", "longC": "lon"})
    rows = rows[["site_id", "fid", "name", "ward", "lon", "lat"]].copy()
    repeated = rows.site_id.duplicated(keep=False)
    rows.loc[repeated, "site_id"] += ":" + rows.loc[repeated, "fid"].astype(str)
    rows[["lon", "lat"]] = rows[["lon", "lat"]].apply(pd.to_numeric, errors="coerce")
    points = rows.dropna(subset=["lon", "lat"])
    if points.site_id.duplicated().any() or points.empty:
        raise ValueError("The municipal register requires distinct site IDs and valid locations")
    grid_path = PROCESSED / "grid.parquet"
    grid = gpd.read_parquet(grid_path)
    sites = gpd.GeoDataFrame(points, geometry=gpd.points_from_xy(points.lon, points.lat), crs=WGS84).to_crs(grid.crs)
    mapped = sites.sjoin(grid[["cell_id", "geometry"]], how="inner", predicate="intersects")
    mapped = mapped.sort_values("cell_id").drop_duplicates("site_id")
    static = grid.set_index("cell_id")[["elevation_m", "drain_density_km_km2"]].replace([np.inf, -np.inf], np.nan)
    overview = mapped[["site_id", "name", "ward", "lon", "lat", "cell_id"]].join(static, on="cell_id")
    overview = overview.astype(object).where(overview.notna(), None)
    by_id = overview.set_index("site_id").to_dict(orient="index")
    events = read_json(REVIEW)
    evidence = read_json(STORM_EVIDENCE)
    occurrences = []
    for report in events:
        for site_id in report["sites"]:
            if site_id not in by_id:
                raise ValueError(f"Reviewed location {site_id} was not found inside the study grid")
            occurrences.append({"event_id": report["event_id"], "date": report["date"], "source": report["source"],
                                "site_id": site_id, **by_id[site_id], "precision": "date",
                                "geocoding": "Approximate location matched by name to the current BMC register",
                                "positional_uncertainty_m": None, "label_use": "historical context only"})
    known_events = {row["event_id"] for row in occurrences}
    if any(row["event_id"] not in known_events for rows in evidence.values() for row in rows):
        raise ValueError("Storm evidence refers to an unknown event")
    for row in evidence["actions"]:
        row["name"] = by_id[row["site_id"]]["name"]
    xy = np.column_stack([mapped.geometry.x, mapped.geometry.y])
    centers = grid.geometry.representative_point()
    counts = KDTree(xy).query_radius(np.column_stack([centers.x, centers.y]), r=RADIUS_M, count_only=True)
    write_json(HISTORY, {
        "status": "documented_occurrences", "register_source": published["url"], "register_rows": len(rows),
        "mapped_sites": len(mapped), "locations": overview.to_dict(orient="records"), "occurrences": occurrences,
        "event_counts_by_year": dict(sorted(Counter(event[:4] for event in known_events).items())),
        "geographic_context": geographic_context(grid, {row["cell_id"] for row in occurrences}),
        "storm_evidence": evidence, "storm_evidence_sha256": digest(STORM_EVIDENCE),
        "archived_forecast_hours": matching_forecasts({row["date"] for row in occurrences}),
        "grid_sha256": digest(grid_path), "register_sha256": published["sha256"], "review_sha256": digest(REVIEW),
        "susceptibility": {"method": "Count of registered locations within 500 m of each cell's representative point",
                           "radius_m": RADIUS_M, "values": dict(zip(grid.cell_id, map(int, counts)))},
    })
    print(f"Mapped {len(mapped)}/{len(rows)} registered locations and {len(occurrences)} reported waterlogging instances")


if __name__ == "__main__":
    build()
