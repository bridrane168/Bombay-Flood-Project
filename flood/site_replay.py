"""Prepare prospective site-level records without converting site checks to cell labels."""

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd

from .common import HORIZON, PROCESSED, WGS84, atomic_output, read_json
from .model import utc
from .weather import ROOT, forecast_hours


def join_sites(observations, snapshots, grid=None):
    fields = ["site_id", "event_id", "lon", "lat", "observed_at", "received_at", "status", "source", "confidence"]
    if observations.empty or not set(fields).issubset(observations.columns):
        raise ValueError(f"Provide reviewed site checks with {', '.join(fields)}")
    frame = observations[fields].copy()
    if (frame.isna().any().any() or any(frame[key].astype(str).str.strip().eq("").any()
                                     for key in ["site_id", "event_id", "source"])
            or not frame.status.isin(["flooded", "dry", "unknown"]).all()
            or not frame.confidence.isin(["high", "medium", "low"]).all()
            or not pd.to_numeric(frame.lon, errors="coerce").between(-180, 180).all()
            or not pd.to_numeric(frame.lat, errors="coerce").between(-90, 90).all()):
        raise ValueError("Invalid reviewed site check")
    frame["observed_at"] = utc(frame.observed_at, "Site target times")
    frame["received_at"] = utc(frame.received_at, "Site receipt times")
    if frame.duplicated(["site_id", "observed_at"]).any() or frame.received_at.lt(frame.observed_at).any():
        raise ValueError("Each site and observation time must be unique, with a later or equal receipt")
    frame["issue_utc"] = frame.observed_at - pd.Timedelta(minutes=HORIZON)
    frame["flooded_at_site"] = frame.status.map({"flooded": 1, "dry": 0}).where(frame.confidence.ne("low")).astype("Int64")
    for key in ("depth_cm", "positional_uncertainty_m"):
        if key in observations:
            values = pd.to_numeric(observations[key], errors="coerce")
            if (observations[key].notna() & ~values.between(0, float("inf"), inclusive="left")).any():
                raise ValueError(f"{key} requires a nonnegative finite number or a blank")
            frame[key] = values
    if grid is not None:
        frame = map_sites(frame, grid)
    archive = []
    for snapshot in snapshots:
        for initialized, received, start, end, row in forecast_hours(snapshot):
            archive.append({"issue_utc": start, "observed_at": end, "forecast_received_utc": received,
                            "forecast_cycle_utc": initialized, "context_gfs_rain_mm": row["rain_mm"],
                            "context_gfs_lon": snapshot["longitude"], "context_gfs_lat": snapshot["latitude"],
                            "forecast_source": snapshot.get("source_url")})
    if archive:
        forecasts = pd.DataFrame(archive).sort_values(["forecast_cycle_utc", "forecast_received_utc"],
                                                       ascending=[False, True]).drop_duplicates(["issue_utc", "observed_at"])
        return frame.merge(forecasts, on=["issue_utc", "observed_at"], how="left", validate="many_to_one")
    return frame.assign(context_gfs_rain_mm=float("nan"))


def map_sites(frame, grid):
    # A GPS uncertainty radius may span more than one cell. Keep that row without a cell assignment.
    cells = grid.to_crs(32643)
    sites = gpd.GeoDataFrame(frame, geometry=gpd.points_from_xy(frame.lon, frame.lat), crs=WGS84).to_crs(cells.crs)
    matches = sites[["geometry"]].sjoin(cells[["cell_id", "geometry"]], predicate="intersects")
    matches = matches[~matches.index.duplicated(keep=False)]
    distances = sites.geometry.loc[matches.index].distance(cells.geometry.boundary.loc[matches.index_right], align=False)
    if "positional_uncertainty_m" in frame:
        matches = matches[frame.loc[matches.index, "positional_uncertainty_m"].fillna(0).le(distances)]
    columns = ["cell_id", "elevation_m", "slope_deg", "relief_m", "drain_density_km_km2"]
    return frame.join(matches.cell_id.rename("context_cell_id")).join(
        cells[columns].set_index("cell_id").add_prefix("context_"), on="context_cell_id")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checks", type=Path)
    parser.add_argument("--output", type=Path, default=PROCESSED / "site_weather_replay.parquet")
    parser.add_argument("--grid", type=Path, default=PROCESSED / "grid.parquet")
    args = parser.parse_args()
    captures = [read_json(path) for path in sorted((ROOT / "snapshots").glob("*.json"))]
    replay = join_sites(pd.read_csv(args.checks, dtype={"site_id": str, "event_id": str}),
                        captures, gpd.read_parquet(args.grid))
    atomic_output(args.output, lambda path: replay.to_parquet(path, index=False))
    print(f"{len(replay)} site checks, {replay.context_gfs_rain_mm.notna().sum()} with an exact issue-time GFS interval")
