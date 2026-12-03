"""Data and presentation contracts for the simulation-trained application."""

from collections import Counter
from functools import lru_cache
import json

import geopandas as gpd
import numpy as np
import pandas as pd
from sklearn.neighbors import KDTree

from .bmc_rain import live_summary
from .common import HORIZON, PROCESSED, RAW, ROOT, WGS84, digest, read_json
from .history import HISTORY
from .phase2 import inference
from .phase2.features import (HOUR, HYPOTHETICAL, IMERG, OUT, P1, PERSIANN, PROVENANCE,
                              RAIN, TERRAIN, URBAN, archive_files, read_archive, scenario_features, utc)
from .weather import conditions

GEOGRAPHY = OUT / "geography.parquet"
EVALUATION = OUT / "evaluation.json"
WARDS = RAW / "boundary/mumbai.geojson"
LEGACY_GRID = PROCESSED / "grid.parquet"
OPERA = P1 / "satellite_observations.parquet"
GFM = P1 / "gfm_observations.parquet"
TARGET = "Shallow ponding at least 2 cm deep across at least 5% of eligible modeled land at the target time."
RISK_BANDS = {"low": 0, "moderate": .2, "high": .5, "very_high": .75}
RAIN_NAMES = {IMERG: "NASA IMERG Final V07", PERSIANN: "UCI PERSIANN-CCS hourly",
              HYPOTHETICAL: "User-supplied hourly depths"}
STATIC = [*TERRAIN, *URBAN, "eligible_land_fraction", "permanent_water_fraction",
          "seasonal_water_fraction", "dem_coverage_estimate"]
PREPARED_ERRORS = (OSError, ValueError, TypeError, KeyError, ImportError)


def revision(*paths):
    versions = []
    for path in paths:
        try:
            stat = path.stat()
            versions.append((stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            versions.append(None)
    return tuple(versions)


def scalar(value):
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, np.generic):
        return value.item()
    return value


def columns(frame):
    return frame.astype(object).where(frame.notna(), None).to_dict(orient="index")


@lru_cache(maxsize=2)
def wards(_version):
    receipt = read_json(WARDS.with_suffix(".source.json"))
    if digest(WARDS) != receipt["geojson_sha256"]:
        raise ValueError("The ward boundaries differ from their source receipt.")
    return gpd.read_file(WARDS)[["ward", "geometry"]]


@lru_cache(maxsize=2)
def grid(_version):
    frame = gpd.read_parquet(GEOGRAPHY).set_index("cell_id", verify_integrity=True)
    frame["ward"] = None
    try:
        boundary = wards(revision(WARDS, WARDS.with_suffix(".source.json"))).to_crs(frame.crs)
    except PREPARED_ERRORS:
        return frame
    overlaps = gpd.overlay(frame[["geometry"]].reset_index(), boundary, keep_geom_type=True)
    overlaps["overlap"] = overlaps.area
    largest = (overlaps.sort_values(["overlap", "ward"], ascending=[False, True])
               .drop_duplicates("cell_id").set_index("cell_id"))
    frame["ward"] = largest.ward.reindex(frame.index)
    return frame


def grid_version():
    return revision(GEOGRAPHY, WARDS, WARDS.with_suffix(".source.json"))


@lru_cache(maxsize=2)
def grid_collection(version):
    frame = grid(version).to_crs(WGS84)
    return frame.assign(cell_id=frame.index).to_json(na="null")


@lru_cache(maxsize=4)
def rainfall_archive(source, _version):
    return read_archive(source)


def archive(source):
    if source not in (IMERG, PERSIANN):
        raise ValueError("Select an archived IMERG or PERSIANN rainfall product.")
    return rainfall_archive(source, revision(*archive_files(source)))


@lru_cache(maxsize=4)
def archive_options(source, _version, _grid_version):
    rain = archive(source)
    eligible = grid(_grid_version).query("eligibility == 'eligible'")
    # Count coverage using the actual grid-to-native-pixel mapping and three consecutive hours.
    hourly = rain.hourly.asfreq("h")
    complete = (np.isfinite(hourly) & hourly.ge(0)).astype(int).rolling(3).sum().eq(3)
    weights = rain.mapping.reindex(eligible.index).value_counts()
    coverage = complete.astype(int).mul(weights.reindex(complete.columns, fill_value=0)).sum(axis=1)
    peaks = hourly.max(axis=1)
    return [{"issue_utc": stamp.isoformat(), "date": stamp.tz_convert("Asia/Kolkata").date().isoformat(),
             "cells_with_rainfall": int(count), "peak_native_hour_mm": float(peaks.loc[stamp])}
            for stamp, count in coverage[coverage.gt(0)].items()]


def options():
    manifest = inference.load_manifest()
    model_options = [{"model_id": model, "algorithm": row["algorithm"], "configuration": row["configuration"],
                      "features": row["features"], "threshold": row["threshold"],
                      "available": (inference.MODEL_ROOT / manifest["run"] / f"{model}.joblib").is_file()}
                     for model, row in manifest["models"].items()]
    sources = []
    for source, resolution in ((IMERG, .1), (PERSIANN, .04)):
        try:
            issues = archive_options(source, revision(*archive_files(source)), grid_version())
            detail = None
        except PREPARED_ERRORS as error:
            issues, detail = [], str(error)
        sources.append({"source": source, "name": RAIN_NAMES[source], "native_resolution_deg": resolution,
                        "status": "available" if issues else "unavailable", "issues": issues, "detail": detail})
    usable = [dict(row, source=item["source"]) for item in sources for row in item["issues"]]
    default = max(usable, key=lambda row: (row["cells_with_rainfall"], row["peak_native_hour_mm"]), default=None)
    return {"status": "available", "selected_model": manifest["selected"],
            "models": list(manifest["models"]), "model_options": model_options,
            "rainfall_sources": sources, "default_historical": default,
            "historical": ([default] if default else []),
            "forecast_horizon_minutes": HORIZON, "prediction_target": TARGET,
            "training_label_provenance": PROVENANCE}


def current_rainfall(now=None):
    now = pd.Timestamp.now(tz="UTC") if now is None else utc(now)
    gauges = live_summary(now)
    outlook = conditions(now)
    return {"status": "unavailable", "checked_at_utc": now.isoformat(),
            "detail": "Current rainfall predictions are unavailable. No compatible provider has supplied "
                      "three consecutive, timely hourly observations for this model.",
            "rainfall_source": None, "measurement_end_utc": None, "published_utc": None,
            "native_resolution_deg": None, "freshness": "unavailable",
            "providers": [
                {"name": RAIN_NAMES[IMERG], "native_resolution_deg": .1, "status": "delayed_archive",
                 "detail": "Final is released months later. The distinct Early run has approximately four hours of latency."},
                {"name": RAIN_NAMES[PERSIANN], "native_resolution_deg": .04, "status": "unverified_realtime",
                 "detail": "The documented realtime stream can lag around an hour and is reprocessed later. "
                           "Fresh granule delivery and equivalence to the training archive are unverified."},
                {"name": "BMC station observations", "native_resolution_deg": None, "status": gauges["status"],
                 "detail": "Point gauges at 15-minute intervals are weather context. "
                           "The Phase 2 models were trained with satellite rainfall fields.",
                 "measurement_end_utc": gauges["latest_measurement_utc"], "published_utc": None,
                 "readings": gauges["readings"]},
                {"name": "NOAA GFS via Open-Meteo", "native_resolution_deg": .25, "status": outlook["status"],
                 "detail": "Regional model forecasts describe future rainfall rather than hourly observations.",
                 "initialized_utc": outlook.get("initialized_utc"), "received_utc": outlook.get("received_utc")},
            ]}


SATELLITE = {
    "opera": (OPERA, "pass_id", "temporary_water_fraction", "eligible_land_observation_coverage",
              "NASA OPERA DSWx-S1 V1 BWTR"),
    "gfm": (GFM, "scene_id", "flood_fraction", "classifying_coverage",
            "Copernicus EMS Global Flood Monitoring"),
}


@lru_cache(maxsize=6)
def satellite_rows(product, _version):
    path, key, fraction, coverage, _ = SATELLITE[product]
    fields = ["cell_id", key, "target_utc", "published_utc", fraction, coverage]
    if product == "opera":
        fields.append("target_status")
    rows = pd.read_parquet(path, columns=fields).rename(columns={key: "pass_id", fraction: "fraction",
                                                                 coverage: "coverage"})
    if product == "opera":
        supported = rows.target_status.isin(["proxy_detected", "proxy_not_detected", "ambiguous_below_threshold"])
        rows["fraction"] = rows.fraction.where(supported)
        rows["detected"] = rows.target_status.eq("proxy_detected")
    else:
        rows["detected"] = rows.fraction.gt(0)
    return rows


@lru_cache(maxsize=2)
def incident_file(_version):
    data = read_json(HISTORY)
    if data["grid_sha256"] != digest(LEGACY_GRID):
        raise ValueError("The historical locations are mapped to a different grid.")
    return data


def history_version():
    return revision(HISTORY, LEGACY_GRID, OPERA, GFM)


@lru_cache(maxsize=4)
def history(_version, _grid_version):
    frame = grid(_grid_version)
    result = pd.DataFrame(index=frame.index)
    try:
        evidence = incident_file(revision(HISTORY, LEGACY_GRID))
    except PREPARED_ERRORS:
        evidence = {}
    reports = {}
    register = {}
    for row in evidence.get("occurrences", []):
        reports.setdefault(row["cell_id"], []).append({key: row[key] for key in
                                                       ("name", "date", "source", "event_id")})
    for row in evidence.get("locations", []):
        register.setdefault(row["cell_id"], []).append(row["name"])
    result["incident_count"] = pd.Series({cell: len(rows) for cell, rows in reports.items()}, dtype="Int64")
    result["incident_dates"] = pd.Series({cell: sorted({row["date"] for row in rows}) for cell, rows in reports.items()})
    result["incidents"] = pd.Series(reports)
    result["registered_locations"] = pd.Series(register)
    result["report_coverage"] = "Sparse, date-level reports. Survey coverage is unknown." if evidence else None
    result["register_source"] = evidence.get("register_source")
    if reports:
        locations = [row for row in evidence["locations"] if row["cell_id"] in reports and
                     any(item["name"] == row["name"] for item in reports[row["cell_id"]])]
        sites = gpd.GeoSeries(gpd.points_from_xy([row["lon"] for row in locations], [row["lat"] for row in locations]),
                              crs=WGS84).to_crs(frame.crs)
        centers = gpd.GeoSeries(gpd.points_from_xy(frame.longitude, frame.latitude), index=frame.index,
                                crs=WGS84).to_crs(frame.crs)
        result["distance_to_recorded_waterlogging_m"] = KDTree(np.column_stack([sites.x, sites.y])).query(
            np.column_stack([centers.x, centers.y]), k=1)[0][:, 0]
    else:
        result["distance_to_recorded_waterlogging_m"] = None
    for product, (path, _, _, _, source) in SATELLITE.items():
        try:
            rows = satellite_rows(product, revision(path))
        except PREPARED_ERRORS:
            rows = None
        valid = None if rows is None else rows[rows.fraction.notna()].groupby("cell_id")
        result[f"{product}_source"] = source if valid is not None else None
        result[f"{product}_valid_observations"] = None if valid is None else valid.size().reindex(frame.index, fill_value=0)
        result[f"{product}_detection_count"] = None if valid is None else valid.detected.sum()
        result[f"{product}_detection_frequency"] = None if valid is None else valid.detected.mean()
        result[f"{product}_mean_coverage"] = None if valid is None else valid.coverage.mean()
    return columns(result)


def events():
    try:
        evidence = incident_file(revision(HISTORY, LEGACY_GRID))
    except PREPARED_ERRORS:
        evidence = {}
    incidents = evidence.get("occurrences", [])
    passes = []
    for product, (path, _, _, _, source) in SATELLITE.items():
        try:
            rows = satellite_rows(product, revision(path))
        except PREPARED_ERRORS:
            continue
        for pass_id, group in rows.groupby("pass_id"):
            date = group.target_utc.iloc[0]
            passes.append({"product": product, "pass_id": pass_id, "source": source,
                           "date": date.tz_convert("Asia/Kolkata").date().isoformat(),
                           "observed_at": date.isoformat(), "published_utc": scalar(group.published_utc.max()),
                           "cells_with_coverage": int(group.fraction.count()),
                           "cells_with_detection": int(group.detected.sum())})
    return {"status": "available" if incidents or passes else "unavailable",
            "locations": evidence.get("locations", []), "incidents": incidents, "passes": passes,
            "register_source": evidence.get("register_source")}


def satellite_pass(product, pass_id):
    path, _, _, _, source = SATELLITE[product]
    rows = satellite_rows(product, revision(path))
    rows = rows[rows.pass_id.eq(pass_id)].set_index("cell_id")
    if rows.empty:
        raise KeyError(pass_id)
    observed = rows[rows.fraction.notna()]
    return {"status": "observed", "source": source, "data_timestamp": scalar(rows.target_utc.iloc[0]),
            "published_utc": scalar(rows.published_utc.max()), "values": observed.fraction.to_dict(),
            "coverage": observed.coverage.to_dict()}


def risk_level(probability):
    if probability is None:
        return "unavailable"
    return next(band for band, lower in reversed(RISK_BANDS.items()) if probability >= lower)


@lru_cache(maxsize=2)
def scenario_bounds(run, dataset_sha256, _revision):
    try:
        report = read_json(EVALUATION)
        if report["run"] != run or report["dataset"]["sha256"] != dataset_sha256:
            return None
        quantiles = report["exploratory_data_analysis"]["feature_quantiles"]
        bounds = [(float(quantiles[key]["0.0"]), float(quantiles[key]["1.0"])) for key in RAIN]
        if all(np.isfinite([low, high]).all() and low <= high for low, high in bounds):
            return bounds
    except PREPARED_ERRORS:
        pass
    return None


def scenario_warnings(rain, run, dataset_sha256, report_revision):
    bounds = scenario_bounds(run, dataset_sha256, report_revision)
    if bounds is None:
        return ["The saved rainfall ranges for this fitted run are unavailable."]
    labels = ("latest hourly depth", "three-hour total", "peak hourly depth", "change from the preceding hour")
    outside = [label for label, value, (low, high) in zip(labels, rain.iloc[0], bounds)
               if not low <= value <= high and not np.isclose(value, low if value < low else high, atol=1e-7)]
    if outside:
        return ["Outside the recorded training dataset range for " + ", ".join(outside)
                + ". Interpret these model estimates with extra caution."]
    return []


def rainfall_summary(hourly):
    rows = []
    for end, depths in hourly.iterrows():
        valid = depths[np.isfinite(depths) & depths.ge(0)]
        rows.append({"start_utc": (end - HOUR).isoformat(), "end_utc": end.isoformat(),
                     "median_mm": scalar(valid.median()) if len(valid) else None,
                     "max_mm": scalar(valid.max()) if len(valid) else None,
                     "areas_with_rainfall": len(valid), "areas_requested": len(depths)})
    return rows


def rainfall_on_date(source, date):
    rain = archive(source)
    # Use the interval end for the selected IST issue date, as in the replay catalog.
    local_dates = rain.hourly.index.tz_convert("Asia/Kolkata").date
    hourly = rain.hourly.loc[local_dates == date].dropna(how="all")
    return {"status": "available" if len(hourly) else "unavailable", "name": RAIN_NAMES[source],
            "native_resolution_deg": rain.native_resolution_deg, "date": date.isoformat(),
            "published_utc": None, "hourly": rainfall_summary(hourly)}


def prediction(issue, mode, source, depths, cell, model):
    fitted, metadata = inference.load_model(model)
    model = fitted["model_id"]
    directory = inference.MODEL_ROOT / fitted["run"]
    artifact = directory / (model + ".joblib")
    # Validate the artifact before using cached predictions. A deleted or changed model fails closed.
    model_revision = (fitted["run"], metadata["artifact_sha256"], metadata["threshold"],
                      revision(artifact, directory / "manifest.json"))
    rain_revision = revision(*archive_files(source)) if mode == "historical" else ()
    report_revision = revision(EVALUATION) if mode == "scenario" else ()
    return prediction_payload(issue, mode, source, depths, cell, model, model_revision, rain_revision,
                              grid_version(), history_version(), report_revision)


@lru_cache(maxsize=8)
def prediction_payload(issue, mode, source, depths, cell, model, _model_version, _rain_version, grid_key,
                       history_key, report_revision):
    bundle, metadata = inference.load_model(model)
    if (bundle["run"], metadata["artifact_sha256"], metadata["threshold"]) != _model_version[:3]:
        raise inference.PredictionUnavailable("The active model changed during this request. Retry the prediction.")
    frame = grid(grid_key)
    subset = frame.loc[[cell]] if cell is not None else frame
    cutoff = issue.floor("h")
    if mode == "historical":
        product = archive(source)
        rain = product.features_at(subset.index, issue)
        hourly = product.history_at(issue)
        pixel_ids = product.mapping.reindex(subset.index)
        hourly_by_cell = hourly.reindex(columns=pixel_ids).T.set_axis(subset.index)
        resolution = product.native_resolution_deg
        freshness = "retrospective_original_delivery_unknown"
    else:
        rain = scenario_features(subset.index, issue, depths)
        hourly = pd.DataFrame({"scenario": depths}, index=pd.date_range(end=cutoff, periods=3, freq="h"))
        hourly_by_cell = pd.DataFrame([depths] * len(subset), index=subset.index)
        resolution, freshness = None, "hypothetical"
        source = HYPOTHETICAL
    predictions, metadata = inference.predict_replay(subset, rain, issue, source, cutoff, mode,
                                                     fitted=(bundle, metadata))
    result = inference.payload(predictions, metadata)
    if mode == "scenario":
        result["scenario_warnings"] = scenario_warnings(rain, bundle["run"], metadata.get("dataset_sha256"),
                                                        report_revision)
    spatial = columns(subset[["latitude", "longitude", "ward", "area_m2", "eligibility", *STATIC]])
    rain_features = columns(rain[RAIN])
    context = history(history_key, grid_key)
    rain_histories = hourly_by_cell.to_numpy()
    counts = Counter()
    for row, hours in zip(result["predictions"], rain_histories):
        grid_id = row["grid_id"]
        band = risk_level(row["probability"])
        counts[band] += 1
        row.update(**spatial[grid_id], **rain_features[grid_id], flood_probability=row["probability"],
                   geometry_ref={"layer": "/api/layers/grid", "feature_id": grid_id},
                   issue_timestamp=row["issue_utc"], target_timestamp=row["target_utc"],
                   forecast_horizon_minutes=HORIZON, algorithm=metadata["algorithm"],
                   classification_threshold=metadata["threshold"], rainfall_freshness=freshness,
                   rainfall_history_mm=[scalar(value) for value in hours], risk_level=band,
                   prediction_status=row["status"], prediction_mode=mode,
                   prediction_target=TARGET, training_label_provenance=PROVENANCE,
                   historical_flood_information=context[grid_id])
    available = result["values"].values()
    result.update(algorithm=metadata["algorithm"], rainfall_source=source, rainfall_freshness=freshness,
                  rainfall={"source": source, "name": RAIN_NAMES[source], "native_resolution_deg": resolution,
                            "measurement_end_utc": cutoff.isoformat(), "published_utc": None,
                            "freshness": freshness, "hourly": rainfall_summary(hourly)},
                  prediction_target=TARGET, training_label_provenance=PROVENANCE,
                  summary={"total_cells": len(subset), "eligible_cells": int(subset.eligibility.eq("eligible").sum()),
                           "available_cells": result["cells_scored"], "unavailable_cells": counts["unavailable"],
                           "predicted_flooded_cells": sum(row["predicted_flood"] is True for row in result["predictions"]),
                           "high_risk_cells": counts["high"] + counts["very_high"],
                           "max_probability": max(available, default=None),
                           "risk_counts": {band: counts[band] for band in [*RISK_BANDS, "unavailable"]}})
    # Cache compact response bytes as well as the scoring work. The rows need no second JSON pass on a hit.
    return json.dumps(result, allow_nan=False, separators=(",", ":")).encode("utf-8"), bool(result["cells_scored"])


def datasets():
    catalog = read_json(ROOT / "data/phase3-datasets.json")
    return [{**item, "status": "available locally" if all((ROOT / path).is_file() for path in item["files"])
             else "unavailable locally"} for item in catalog]
