"""Build and verify versioned Phase 1 research datasets without fitting models."""

import argparse
from collections import Counter
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from . import model
from .common import (DRAIN_FEATURES, PROCESSED, RAIN_FEATURES, RAW, ROOT, TERRAIN_FEATURES,
                     atomic_output, digest, read_json, write_json)
from .phase1_acquire import HALF_HOUR
from .phase1_observations import StudyPixels, copernicus_gfm_observations, satellite_observations, validate_grid
from .phase1_rain import (PERSIANN_PRODUCT, PERSIANN_RAIN, archived_forecasts, locally_received_forecasts,
                         native_rain, read_persiann, retrospective_features)
from .satellite import MIN_COVERAGE, MIN_PIXELS, WATER_FRACTION

OUTPUT = PROCESSED / "phase1"
FEATURES_A = RAIN_FEATURES
FEATURES_B = FEATURES_A + TERRAIN_FEATURES + ["relative_elevation_m"]
FEATURES_C = FEATURES_B + DRAIN_FEATURES + ["worldcover_built_fraction_2021"]
FEATURE_SETS = {"A_rainfall": FEATURES_A, "B_rainfall_terrain": FEATURES_B, "C_rainfall_terrain_drainage_urban": FEATURES_C}
EXPLORATORY_FEATURE_SETS = {key: PERSIANN_RAIN + [name for name in group if name not in RAIN_FEATURES]
                            for key, group in FEATURE_SETS.items()}
GROUP_GAP = pd.Timedelta(hours=72)
ANTECEDENT = pd.Timedelta(hours=24)
OBSERVED_AUGUST_STORM = (pd.Timestamp("2025-08-15", tz="Asia/Kolkata").tz_convert("UTC"),
                         pd.Timestamp("2025-08-21", tz="Asia/Kolkata").tz_convert("UTC"))
STATIC_COLUMNS = ["cell_id", "row", "col", "longitude", "latitude", "spatial_block_id",
                  "dem_coverage_estimate", "drainage_vintage_verified", "boundary_vintage_verified",
                  "permanent_water_fraction", "worldcover_known_fraction", *[name for name in FEATURES_C
                                                                            if name not in FEATURES_A]]


def project_path(path):
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def add_event_groups(rows):
    groups = rows[["target_utc"]].drop_duplicates().sort_values("target_utc")
    groups["event_id"] = pd.Series(index=groups.index, dtype="string")
    previous_end = None
    for index, target in groups.target_utc.items():
        start, end = target - ANTECEDENT, target
        if OBSERVED_AUGUST_STORM[0] <= target < OBSERVED_AUGUST_STORM[1]:
            start = min(start, OBSERVED_AUGUST_STORM[0])
            end = OBSERVED_AUGUST_STORM[1]
        if previous_end is None or start > previous_end + GROUP_GAP:
            group_id = f"window_{target:%Y%m%dT%H%M%SZ}"
            previous_end = end
        else:
            previous_end = max(previous_end, end)
        groups.loc[index, "event_id"] = group_id
    return rows.merge(groups, on="target_utc", validate="many_to_one")


def retrospective_samples(observations, grid, features, mapping, hourly, hourly_mapping):
    rows = observations.loc[observations.temporary_water_proxy.notna()].copy()
    rows["imerg_feature_end_utc"] = rows.target_utc.dt.floor("30min")
    rows["rain_feature_end_utc"] = rows.target_utc.dt.floor("h")
    rows["model_issue_utc"] = pd.Series(pd.NaT, index=rows.index, dtype="datetime64[ns, UTC]")
    rows = rows.merge(mapping[["cell_id", "native_index"]], on="cell_id", validate="many_to_one")
    imerg = features[["native_index", "rain_feature_end_utc", "native_lon", "native_lat", "product_id",
                      "rain_24h_window_start_utc", *FEATURES_A]].rename(
        columns={column: ("imerg_feature_end_utc" if column == "rain_feature_end_utc" else f"imerg_{column}")
                 for column in features.columns if column != "native_index"})
    rows = rows.merge(imerg, on=["native_index", "imerg_feature_end_utc"], how="left", validate="many_to_one")
    rows = rows.merge(hourly_mapping[["cell_id", "persiann_pixel_id"]], on="cell_id", validate="many_to_one")
    rain_columns = ["persiann_pixel_id", "interval_end_utc", "native_lon", "native_lat", "product_id",
                    "source_asset", *PERSIANN_RAIN]
    hourly = hourly[rain_columns].rename(columns={"interval_end_utc": "rain_feature_end_utc",
                                                "product_id": "rainfall_product_id",
                                                "source_asset": "latest_rain_asset"})
    rows = rows.merge(hourly, on=["persiann_pixel_id", "rain_feature_end_utc"], how="left", validate="many_to_one")
    rows = rows.merge(grid[STATIC_COLUMNS], on="cell_id", validate="many_to_one")
    rows["eligible_rainfall"] = rows[PERSIANN_RAIN].notna().all(axis=1)
    rows["eligible_imerg_24h"] = rows[[f"imerg_{name}" for name in FEATURES_A]].notna().all(axis=1)
    rows["rain_group_window_start_utc"] = rows.rain_feature_end_utc - ANTECEDENT
    rows["eligible_terrain"] = (rows.dem_coverage_estimate.ge(.8)
                                & rows[[name for name in FEATURES_B if name not in FEATURES_A]].notna().all(axis=1))
    rows["eligible_drainage_urban"] = rows[[*DRAIN_FEATURES, "worldcover_built_fraction_2021"]].notna().all(axis=1)
    rows["common_feature_sample"] = rows.eligible_rainfall & rows.eligible_terrain & rows.eligible_drainage_urban
    return rows


def eligible_verified_support(rows):
    fraction = pd.to_numeric(rows.spatial_support_fraction, errors="coerce")
    return ((rows.flooded.eq(1) & rows.spatial_support.eq("flood_extent") & fraction.gt(0) & fraction.le(1 + 1e-9))
            | (rows.flooded.eq(0) & rows.spatial_support.eq("surveyed_dry_extent") & fraction.between(1 - 1e-9, 1 + 1e-9)))


def operational_samples(grid, processed, raw, forecasts):
    columns = {"cell_id": "string", "event_id": "string", "operational_group_id": "string",
               "source": "string", "geometry_ref": "string", "spatial_support": "string",
               "spatial_support_fraction": "float64", "confidence": "string", "flooded": "Int8",
               **{name: "datetime64[ns, UTC]" for name in ("issue_utc", "observed_at", "available_at",
                                                          "rain_feature_end_utc", "rain_24h_window_start_utc",
                                                          "rain_latest_available_utc")},
               "rainfall_product_id": "string", "spatial_block_id": "string",
               **{name: "float64" for name in FEATURES_C}, "eligible_terrain": "bool",
               "eligible_drainage_urban": "bool", "common_feature_sample": "bool",
               "forecast_rain_60m_mm": "float64", "forecast_cycle_utc": "datetime64[ns, UTC]",
               "forecast_valid_end_utc": "datetime64[ns, UTC]", "forecast_local_receipt_utc": "datetime64[ns, UTC]"}
    empty = pd.DataFrame({key: pd.Series(dtype=dtype) for key, dtype in columns.items()})
    # The legacy reviewed input and rain contracts are reused directly on the normal project layout.
    if processed != PROCESSED or raw != RAW:
        return empty, {"verified_cell_labels": 0, "blockers": ["Operational inputs use the standard project layout"]}
    blockers = []
    labels = None
    try:
        labels = model.label_rows()
        if not labels.cell_id.isin(grid.cell_id).all():
            raise model.Unavailable("Reviewed labels refer to unknown cells")
        if not {"spatial_support", "spatial_support_fraction"}.issubset(labels):
            raise model.Unavailable("Reviewed labels lack Phase 1 wet/dry extent support metadata")
        labels = labels.loc[eligible_verified_support(labels)].copy()
    except model.Unavailable as exc:
        labels = None
        blockers.append(str(exc))
    archive_exists = model.ARCHIVE.is_file()
    if not archive_exists:
        blockers.append("Missing data/raw/rainfall/archive.parquet with historic issue-time receipts")
    try:
        _, provenance = model.approved_evidence()
    except model.Unavailable as exc:
        provenance = None
        blockers.append(str(exc))
    report = {"verified_cell_labels": 0 if labels is None else len(labels),
              "verified_positives": 0 if labels is None else int(labels.flooded.eq(1).sum()),
              "verified_negatives": 0 if labels is None else int(labels.flooded.eq(0).sum()),
              "blockers": blockers}
    if labels is None or labels.empty or not archive_exists or provenance is None:
        return empty, report
    rain_spec = provenance["issue_rain"]
    validity = max(pd.Timestamp(provenance[key]["valid_from_utc"]) for key in ("boundary", "terrain", "drainage"))
    labels = labels.loc[labels.issue_utc.ge(validity)].copy()
    if labels.empty:
        blockers.append("Reviewed labels predate approved boundary, terrain or drainage validity")
        return empty, report
    rain = model.read_rain(model.ARCHIVE, rain_spec["product_id"], expected_grid=digest(processed / "grid.parquet"))
    labels[FEATURES_A] = model.rain_features(labels, rain, rain_spec["lag_minutes"])
    labels = labels.loc[labels[FEATURES_A].notna().all(axis=1)].copy()
    labels["rain_feature_end_utc"] = labels.issue_utc - pd.Timedelta(minutes=rain_spec["lag_minutes"])
    labels["rain_24h_window_start_utc"] = labels.rain_feature_end_utc - ANTECEDENT
    receipts = []
    for offset in range(48):
        keys = pd.MultiIndex.from_arrays([labels.cell_id, labels.rain_feature_end_utc - offset * HALF_HOUR],
                                         names=["cell_id", "end_utc"])
        receipts.append(rain.available_utc.reindex(keys).reset_index(drop=True))
    labels["rain_latest_available_utc"] = pd.concat(receipts, axis=1).max(axis=1).array
    labels["rainfall_product_id"] = rain_spec["product_id"]
    labels = labels.merge(grid[STATIC_COLUMNS], on="cell_id", validate="many_to_one")
    labels["eligible_terrain"] = labels.dem_coverage_estimate.ge(.8) & labels[FEATURES_B].notna().all(axis=1)
    urban_supported = labels.issue_utc.ge(pd.Timestamp("2022-01-01", tz="UTC"))
    labels["worldcover_built_fraction_2021"] = labels.worldcover_built_fraction_2021.where(urban_supported)
    labels["eligible_drainage_urban"] = labels[FEATURES_C].notna().all(axis=1)
    labels["common_feature_sample"] = labels.eligible_terrain & labels.eligible_drainage_urban
    labels = labels.merge(operational_groups(labels), on="event_id", validate="many_to_one")
    if len(forecasts):
        labels = labels.merge(forecasts, on="issue_utc", how="left", validate="many_to_one")
    else:
        for name in columns:
            if name.startswith("forecast_"):
                labels[name] = empty[name].reindex(labels.index)
    return labels, report


def operational_groups(rows):
    spans = rows.groupby("event_id").agg(start=("rain_24h_window_start_utc", "min"), end=("observed_at", "max"))
    spans = spans.sort_values(["start", "end"])
    previous_end = None
    for name, row in spans.iterrows():
        if previous_end is None or row.start > previous_end + GROUP_GAP:
            group_id = f"operational_{row.start:%Y%m%dT%H%M%SZ}"
            previous_end = row.end
        else:
            previous_end = max(previous_end, row.end)
        spans.loc[name, "operational_group_id"] = group_id
    return spans.reindex(columns=["operational_group_id"]).reset_index()


def assert_temporal_groups(rows, group, start, end):
    spans = rows.groupby(group).agg(start=(start, "min"), end=(end, "max")).sort_values("start")
    if spans.start.le(spans.end.cummax().shift()).any():
        raise ValueError("Antecedent windows overlap between temporal groups")


def assert_spatial_split(train, held_out, buffer_cells=1):
    if set(train.spatial_block_id) & set(held_out.spatial_block_id):
        raise ValueError("A spatial block spans training and holdout")
    forbidden = {(row + dy, col + dx) for row, col in zip(held_out.row, held_out.col)
                 for dy in range(-buffer_cells, buffer_cells + 1) for dx in range(-buffer_cells, buffer_cells + 1)}
    if forbidden.intersection(zip(train.row, train.col)):
        raise ValueError("Training and spatial holdout cells share the requested buffer")


def retrospective_groups(rows):
    groups = []
    for group_id, group in rows.groupby("event_id", sort=True):
        classes = counts(group.temporary_water_proxy)
        groups.append({"event_id": group_id, "first_sensor_utc": group.target_utc.min().isoformat(),
                       "last_sensor_utc": group.target_utc.max().isoformat(), "passes": sorted(group.pass_id.unique()),
                       "rows": len(group), "classes": classes,
                       "matches_independently_documented_august_episode": bool(
                           group.target_utc.between(*OBSERVED_AUGUST_STORM, inclusive="left").any())})
    return groups


def validate_datasets(observations, retrospective, operational):
    if observations.duplicated(["pass_id", "cell_id"]).any():
        raise ValueError("Duplicate orbit/cell support")
    labeled = observations.loc[observations.temporary_water_proxy.notna()]
    if (not labeled.eligible_land_observation_coverage.ge(MIN_COVERAGE).all()
            or not labeled.reference_known_fraction.ge(MIN_COVERAGE).all()
            or not labeled.valid_eligible_land_pixels.ge(MIN_PIXELS).all()
            or not labeled.temporary_water_proxy.isin([0, 1]).all()
            or labeled.loc[labeled.temporary_water_proxy.eq(0), "temporary_water_pixels"].ne(0).any()
            or not labeled.loc[labeled.temporary_water_proxy.eq(1), "temporary_water_fraction"].ge(WATER_FRACTION).all()):
        raise ValueError("Proxy labels violate observation support or class requirements")
    if observations.published_utc.lt(observations.sensor_end_utc).any():
        raise ValueError("Observation publication precedes sensing")
    matched = retrospective.merge(labeled[["pass_id", "cell_id", "target_utc", "temporary_water_proxy"]],
                                  on=["pass_id", "cell_id", "target_utc", "temporary_water_proxy"],
                                  validate="one_to_one")
    if len(matched) != len(retrospective):
        raise ValueError("Dataset B has labels without matching classified satellite support")
    long_history = retrospective.loc[retrospective.eligible_imerg_24h]
    if (retrospective.model_issue_utc.notna().any() or retrospective.temporary_water_proxy.isna().any()
            or retrospective.rain_feature_end_utc.gt(retrospective.target_utc).any()
            or retrospective.imerg_feature_end_utc.gt(retrospective.target_utc).any()
            or not (long_history.imerg_feature_end_utc - long_history.imerg_rain_24h_window_start_utc).eq(ANTECEDENT).all()
            or not retrospective[PERSIANN_RAIN].notna().all(axis=None)
            or not retrospective.rainfall_product_id.eq(PERSIANN_PRODUCT).all()):
        raise ValueError("Retrospective samples violate observed target or historical rainfall requirements")
    if set(FEATURES_C).intersection({"target_utc", "temporary_water_proxy", "water_fraction", "published_utc",
                                    "historical_water_frequency", "flooded", "event_id", "spatial_block_id"}):
        raise ValueError("Target, grouping or historical hotspot information entered the feature contract")
    assert_temporal_groups(retrospective, "event_id", "rain_group_window_start_utc", "target_utc")
    for candidate in (retrospective, operational):
        if set(candidate.columns).intersection({"future_satellite_fraction", "hotspot_frequency"}):
            raise ValueError("Future satellite or hotspot data appeared in an ML table")
    if not operational.empty:
        if (not (operational.observed_at - operational.issue_utc).eq(model.TARGET).all()
                or not operational.rain_feature_end_utc.le(operational.issue_utc).all()
                or not operational.rain_latest_available_utc.le(operational.issue_utc).all()
                or operational.rainfall_product_id.str.contains("IMERG", case=False).any()
                or not eligible_verified_support(operational).all()):
            raise ValueError("Issue-time or verified cell support violation in exact one-hour samples")
        assert_temporal_groups(operational, "operational_group_id", "rain_24h_window_start_utc", "observed_at")
        forecast = operational.loc[operational.forecast_rain_60m_mm.notna()]
        if (not forecast.forecast_cycle_utc.le(forecast.forecast_local_receipt_utc).all()
                or not forecast.forecast_local_receipt_utc.le(forecast.issue_utc).all()
                or not forecast.forecast_valid_end_utc.eq(forecast.observed_at).all()):
            raise ValueError("Forecast used a late cycle, lacked a historical receipt, or had different validity")
    return {
        "proxy_support_and_unknowns": "passed", "retrospective_observed_cutoff_and_continuity": "passed",
        "proxy_and_operational_feature_separation": "passed", "nonoverlapping_event_windows": "passed",
        "spatial_holdout": "guard tested; no research split finalized",
        "exact_one_hour_availability": "passed" if len(operational) else "no eligible rows to validate",
    }


def counts(values):
    return {str(key): int(count) for key, count in values.value_counts(dropna=False).items()}


def build(processed=PROCESSED, raw=RAW, output=OUTPUT):
    if output.resolve() == processed.resolve() or output.resolve().is_relative_to(raw.resolve()):
        raise ValueError("Phase 1 outputs require an isolated directory outside raw inputs")
    metadata = read_json(processed / "metadata.json")
    source_files = [processed / name for name in ("grid.parquet", "rain.parquet", "rain_cells.parquet")]
    for path in source_files:
        if digest(path) != metadata["output_sha256"][path.name]:
            raise ValueError(f"Existing processed data changed: {path}")
    grid = gpd.read_parquet(source_files[0])
    boundary_path = raw / "boundary/mumbai.geojson"
    boundary = gpd.read_file(boundary_path).to_crs(grid.crs).geometry.union_all()
    validate_grid(grid, boundary)
    inputs = raw / "phase1"
    seasonality = raw / "water_history/seasonality.tif"
    worldcover = inputs / "worldcover_2021_mumbai.tif"
    opera_catalog = raw / "opera_dswx_s1/catalog.json"
    study = StudyPixels(grid, seasonality, worldcover)
    grid = study.static()
    observations, tiles = satellite_observations(study, opera_catalog)
    observations = add_event_groups(observations)
    gfm, gfm_summary = copernicus_gfm_observations(study, inputs / "gfm")
    rain, mapping, matching = native_rain(processed, inputs, metadata)
    if set(mapping.cell_id) != set(grid.cell_id):
        raise ValueError("Rainfall spatial mapping does not match the study grid")
    rain_features = retrospective_features(rain)
    forecasts = archived_forecasts(raw / "weather/gfs_archive")
    received = locally_received_forecasts(raw / "weather/snapshots")
    hourly, hourly_mapping = read_persiann(inputs, grid)
    if not gfm.empty:
        gfm["rain_feature_end_utc"] = gfm.target_utc.dt.floor("h")
        gfm = gfm.merge(hourly_mapping[["cell_id", "persiann_pixel_id"]], on="cell_id", validate="many_to_one")
        gfm_rain = hourly[["persiann_pixel_id", "interval_end_utc", *PERSIANN_RAIN]].rename(
            columns={"interval_end_utc": "rain_feature_end_utc"})
        gfm = gfm.merge(gfm_rain, on=["persiann_pixel_id", "rain_feature_end_utc"], how="left", validate="many_to_one")
    candidates = retrospective_samples(observations, grid, rain_features, mapping, hourly, hourly_mapping)
    retrospective = candidates.loc[candidates.eligible_rainfall].reset_index(drop=True)
    operational, blockers = operational_samples(grid, processed, raw, received)
    leakage = validate_datasets(observations, retrospective, operational)
    history_path = ROOT / "data/historical-occurrences.json"
    occurrences = read_json(history_path)
    groups = retrospective_groups(retrospective)
    detected = retrospective.loc[retrospective.temporary_water_proxy.eq(1)]
    detection_repeats = detected.groupby("cell_id").size()
    tables = {
        "static_features.parquet": grid, "rain_native.parquet": rain,
        "rain_retrospective_features.parquet": rain_features, "rain_cell_mapping.parquet": mapping,
        "persiann_hourly_features.parquet": hourly, "persiann_cell_mapping.parquet": hourly_mapping,
        "gfs_archive_hours.parquet": forecasts, "gfs_locally_received_hours.parquet": received,
        "opera_assets.parquet": tiles,
        "satellite_observations.parquet": observations,
        "gfm_observations.parquet": gfm,
        "targets_temporary_water.parquet": observations[[
            "cell_id", "event_id", "pass_id", "target_utc", "published_utc", "observation_source",
            "eligible_land_observation_coverage", "valid_eligible_land_pixels", "temporary_water_fraction",
            "temporary_water_proxy", "target_status", "observation_confidence"]],
        "dataset_a_one_hour.parquet": operational, "dataset_b_retrospective.parquet": retrospective,
    }
    for name, table in tables.items():
        atomic_output(output / name, lambda path: table.to_parquet(path, index=False))
    configuration = {
        "retrospective": {"target": "temporary_water_proxy", "features": EXPLORATORY_FEATURE_SETS,
                          "rainfall_product": PERSIANN_PRODUCT, "minimum_complete_rain_history_hours": 6,
                          "imerg_context_windows": [f"imerg_{name}" for name in FEATURES_A],
                          "common_sample": "common_feature_sample", "training_scope": "exploratory",
                          "drainage": "unknown date; descriptive sensitivity analysis"},
        "exact_one_hour": {"target": "flooded", "features": FEATURE_SETS, "common_sample": "common_feature_sample",
                           "issue_column": "issue_utc", "target_column": "observed_at", "tolerance_minutes": 0,
                           "optional_forecast": {"feature": "forecast_rain_60m_mm",
                                                 "requires": "exact validity and historical local receipt"}},
        "susceptibility": {"target": None, "reason": "No independently monitored representative wet/dry census"},
        "validation": {"time_group": "event_id", "exact_time_group": "operational_group_id",
                       "group_gap_hours_after_antecedent": 72, "space_group": "spatial_block_id",
                       "block_width_m": 4000, "minimum_spatial_buffer_cells": 1},
    }
    write_json(output / "feature_contracts.json", configuration)
    write_json(output / "leakage_report.json", leakage)
    pass_report = []
    for pass_id, rows in observations.groupby("pass_id", sort=True):
        matched = retrospective.loc[retrospective.pass_id.eq(pass_id)]
        pass_report.append({
            "pass_id": pass_id, "utc": rows.target_utc.iloc[0].isoformat(), "event_id": rows.event_id.iloc[0],
            "orbit_track": int(rows.relative_orbit.iloc[0]), "any_valid_cells": int(rows.valid_pixels.gt(0).sum()),
            "valid_pixels": int(rows.valid_pixels.sum()), "grid_pixels": int(rows.study_pixels.sum()),
            "fill_or_no_tile_pixels": int(rows.fill_or_no_tile_pixels.sum()),
            "legacy_coverage_eligible_cells": int((rows.valid_pixels.ge(MIN_PIXELS)
                                                   & rows.observation_coverage.ge(MIN_COVERAGE)).sum()),
            "classes": counts(rows.temporary_water_proxy), "matched_rows": len(matched),
        })
    quality = {
        "grid": {"cells": len(grid), "crs": grid.crs.to_string(), "bounds_wgs84": list(grid.to_crs(4326).total_bounds),
                 "area_km2": float(grid.area.sum() / 1e6), "spatial_blocks": int(grid.spatial_block_id.nunique()),
                 "missing_percent": (grid[STATIC_COLUMNS].isna().mean() * 100).to_dict()},
        "rainfall": {"native_pixels": int(rain.native_index.nunique()), "native_rows": len(rain),
                     "all_interval_times": int(rain.interval_end_utc.nunique()),
                     "usable_intervals": int(rain.loc[rain.rate_mm_h.notna(), "interval_end_utc"].nunique()),
                     "complete_all_pixel_intervals": int(rain.groupby("interval_end_utc").rate_mm_h.count()
                                                        .eq(mapping.native_index.nunique()).sum()),
                     "missing_native_rates": int(rain.rate_mm_h.isna().sum()),
                     "first_start": rain.interval_start_utc.min().isoformat(),
                     "last_end": rain.interval_end_utc.max().isoformat(),
                     "source_delivery_counts": counts(rain.source_delivery), "archived_forecast_rows": len(forecasts),
                     "locally_received_forecast_hours": len(received),
                     "persiann_usable_intervals": int(hourly.loc[hourly.persiann_rain_60m_mm.notna(), "interval_end_utc"].nunique()),
                     "persiann_complete_all_pixel_intervals": int(hourly.groupby("interval_end_utc").persiann_rain_60m_mm
                                                                 .count().eq(hourly.persiann_pixel_id.nunique()).sum()),
                     "persiann_native_pixels": int(hourly.persiann_pixel_id.nunique()),
                     "persiann_missing_native_rates": int(hourly.persiann_rain_60m_mm.isna().sum()),
                     "persiann_first_start": hourly.interval_start_utc.min().isoformat(),
                     "persiann_last_end": hourly.interval_end_utc.max().isoformat(),
                     **matching},
        "satellite": {"local_assets": len(tiles), "selected_assets": int(tiles.selected.sum()),
                      "local_orbits": observations.pass_id.nunique(), "usable_proxy_orbits": labeled_orbits(observations),
                      "cell_times": len(observations), "class_distribution": counts(observations.temporary_water_proxy),
                      "status_distribution": counts(observations.target_status),
                      "confidence_distribution": counts(observations.observation_confidence), "passes": pass_report},
        "copernicus_gfm": {"scenes": gfm_summary, "cell_scene_rows": len(gfm),
                          "observed_cells_with_6h_rain": 0 if gfm.empty else int(
                              (gfm.valid_land_pixels.gt(0) & gfm.persiann_rain_360m_mm.notna()).sum()),
                          "role": "separate flood extent and advisory evidence; same sensor does not provide independent validation"},
        "dataset_a": {"rows": len(operational), "classes": counts(operational.flooded),
                      "independent_test_events_verified": 0, **blockers},
        "dataset_b": {"rows": len(retrospective), "classes": counts(retrospective.temporary_water_proxy),
                      "confidence": counts(retrospective.observation_confidence),
                      "temporal_groups": int(retrospective.event_id.nunique()),
                      "group_details": groups,
                      "independently_documented_storms_with_eligible_rows": sum(
                          group["matches_independently_documented_august_episode"] for group in groups),
                      "previously_unseen_confirmed_test_storms": 0,
                      "cells_with_any_detection": int(len(detection_repeats)),
                      "cells_detected_on_every_usable_pass": int(detection_repeats.eq(labeled_orbits(observations)).sum()),
                      "positive_rows_with_zero_6h_persiann_rain": int(detected.persiann_rain_360m_mm.eq(0).sum()),
                      "groups_by_pass": counts(retrospective.drop_duplicates("pass_id").event_id),
                      "unique_cells": int(retrospective.cell_id.nunique()),
                      "any_imerg_match": int(candidates.imerg_rain_30m_mm.notna().sum()),
                      "imerg_match_by_pass": counts(candidates.loc[candidates.imerg_rain_30m_mm.notna(), "pass_id"]),
                      "matched_imerg_24h_rows": int(retrospective.eligible_imerg_24h.sum()),
                      "eligible_by_feature_set": {"A_rainfall": len(retrospective),
                                                  "B_rainfall_terrain": int(retrospective.eligible_terrain.sum()),
                                                  "C_rainfall_terrain_drainage_urban": int(retrospective.common_feature_sample.sum())},
                      "missing_percent": (retrospective[EXPLORATORY_FEATURE_SETS["C_rainfall_terrain_drainage_urban"]]
                                          .isna().mean() * 100).dropna().to_dict(),
                      "imerg_context_missing_percent": (retrospective[[f"imerg_{name}" for name in FEATURES_A]]
                                                        .isna().mean() * 100).dropna().to_dict()},
        "dataset_c": {"rows": 0, "dated_reports": sum(len(row["sites"]) for row in occurrences),
                      "reported_event_ids": len(Counter(row["event_id"] for row in occurrences))},
    }
    write_json(output / "quality_report.json", quality)
    raw_receipts = [path for path in inputs.rglob("*.source.json")]
    raw_assets = [*(inputs / "imerg").glob("*.csv"), *(inputs / "persiann").glob("*.bin.gz"),
                  *(inputs / "gfm").rglob("*.tif"), inputs / "gfm/stac.json", *(raw / "imerg").glob("*.HDF5"),
                  inputs / "imerg_erddap.das", inputs / "opera_2025_cmr.json", inputs / "persiann/readme.hrly"]
    covered = [*source_files, processed / "metadata.json", boundary_path, seasonality, seasonality.with_suffix(".source.json"),
               worldcover, opera_catalog, history_path, *raw_receipts, *[asset for asset in raw_assets if asset.is_file()],
               *[opera_catalog.parent / name for name in tiles.file],
               *(raw / "weather/gfs_archive").glob("*.grib2"), *(raw / "weather/snapshots").glob("*.json")]
    derived = [*tables, "feature_contracts.json", "leakage_report.json", "quality_report.json"]
    write_json(output / "inventory.json", {
        "input_sha256": {project_path(path): digest(path) for path in sorted(set(covered))},
        "output_sha256": {name: digest(output / name) for name in derived},
        "original_source_sha256": metadata["inputs"],
        "local_opera_catalog": project_path(opera_catalog),
        "forecast_source_receipts": {project_path(path): digest(path) for path in sorted((raw / "weather/gfs_archive").glob("*.json"))},
    })
    return quality


def labeled_orbits(observations):
    return int(observations.loc[observations.temporary_water_proxy.notna(), "pass_id"].nunique())


def verify(output):
    manifest = read_json(output / "inventory.json")
    for section in ("input_sha256", "original_source_sha256", "forecast_source_receipts"):
        for name, expected in manifest[section].items():
            if digest(ROOT / name) != expected:
                raise ValueError(f"Phase 1 source checksum changed: {name}")
    for name, expected in manifest["output_sha256"].items():
        if digest(output / name) != expected:
            raise ValueError(f"Phase 1 output checksum changed: {name}")
    leakage = validate_datasets(*(pd.read_parquet(output / name) for name in
                                  ("satellite_observations.parquet", "dataset_b_retrospective.parquet",
                                   "dataset_a_one_hour.parquet")))
    if leakage != read_json(output / "leakage_report.json"):
        raise ValueError("Persisted and reproduced leakage results differ")
    return read_json(output / "quality_report.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "verify"])
    parser.add_argument("--raw", type=Path, default=RAW)
    parser.add_argument("--processed", type=Path, default=PROCESSED)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    result = (build(args.processed.resolve(), args.raw.resolve(), args.output.resolve())
              if args.action == "build" else verify(args.output.resolve()))
    print(f"{args.action}: {result['grid']['cells']} cells, {result['rainfall']['usable_intervals']} rainfall intervals, "
          f"{result['satellite']['usable_proxy_orbits']} proxy orbits, "
          f"{result['dataset_a']['rows']} exact one-hour samples, {result['dataset_b']['rows']} retrospective samples")


if __name__ == "__main__":
    main()
