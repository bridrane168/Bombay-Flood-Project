"""Build historical forcing, calibrate the simulator and generate future labels."""

from dataclasses import asdict, dataclass, replace
from itertools import groupby

import geopandas as gpd
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, f1_score

from ..common import DRAINS, RAW, ROOT, atomic_output, digest, read_json, write_json
from ..phase1_acquire import verified_cache
from ..phase1_observations import StudyPixels, opera_flags
from ..phase1_rain import read_persiann
from ..satellite import MIN_PIXELS, SOURCES, WATER_FRACTION
from .features import (FEATURES, HORIZON_DELTA, HOUR, IMERG, LABEL, OUT, P1, PERSIANN,
                       PROVENANCE, RAIN, RAW2, feature_frames, hourly_imerg, read_archives)
from .hydrology import CANDIDATES, DEPTHS_M, FLOOD_DEPTH_M, HELD_OUT, STEP_SECONDS, Domain, simulate

CALIBRATION_PASSES = ("S1A-59606", "S1A-59781", "S1A-59956", "S1A-60131")
FIT_END = pd.Timestamp("2025-06-23", tz="UTC")
TUNING_END = pd.Timestamp("2025-07-08", tz="UTC")
DEVELOPMENT_END = pd.Timestamp("2025-07-24", tz="UTC")
GROUP_GAP = pd.Timedelta(hours=72)
SIM_LABEL = "training.parquet"
DATASET_SCHEMA = "mumbai-phase2-hourly-v1"


def parquet(path, frame):
    atomic_output(path, lambda target: frame.to_parquet(target, compression="zstd"))


def phased_static():
    grid = gpd.read_parquet(P1 / "static_features.parquet").reset_index(drop=True)
    # The legacy network contains both proposals and existing drains. Retain only the latter.
    existing = gpd.read_file(DRAINS, columns=["USER_TEXT2"]).query('USER_TEXT2 == "Existing"').to_crs(grid.crs)
    valid = existing.geometry.notna() & ~existing.geometry.is_empty & existing.is_valid
    existing = existing.loc[valid, ["geometry"]].reset_index(drop=True)
    clipped = gpd.overlay(grid[["cell_id", "geometry"]], existing, how="intersection", keep_geom_type=False)
    lengths = clipped.geometry.length.groupby(clipped.cell_id).sum()
    grid["drain_density_km_km2"] = lengths.reindex(grid.cell_id, fill_value=0).to_numpy() * 1000 / grid.area_m2
    points = grid[["cell_id", "geometry"]].set_geometry(grid.representative_point())
    nearest = points.sjoin_nearest(existing, how="left", distance_col="distance")
    grid["drain_distance_m"] = nearest.groupby("cell_id").distance.min().reindex(grid.cell_id).to_numpy()
    return grid, len(existing)


def prepare():
    grid, drain_count = phased_static()
    native = pd.read_parquet(P1 / "rain_native.parquet")
    pixel_map = native[["native_index", "native_lat", "native_lon"]].drop_duplicates().round(2)
    additions = []
    for path in sorted((RAW2 / "imerg").glob("*.csv")):
        if not verified_cache(path):
            raise ValueError(f"Missing receipt for {path.name}")
        rows = pd.read_csv(path, skiprows=[1]).rename(columns={"latitude": "native_lat", "longitude": "native_lon"})
        rows[["native_lat", "native_lon"]] = rows[["native_lat", "native_lon"]].round(2)
        rows = rows.merge(pixel_map, on=["native_lat", "native_lon"], validate="many_to_one")
        rows["interval_end_utc"] = pd.to_datetime(rows.time, utc=True) + pd.Timedelta(minutes=30)
        rows["rain_30m_mm"] = rows.precipitation.where(rows.precipitation.ge(0)) / 2
        additions.append(rows[["native_index", "interval_end_utc", "rain_30m_mm"]])
    imerg = pd.concat([native[["native_index", "interval_end_utc", "rain_30m_mm"]], *additions])
    # Preserve an existing authoritative rate on overlap, but accept new known values for old gaps.
    imerg = (imerg.sort_values("rain_30m_mm", key=lambda x: x.isna(), kind="stable")
             .drop_duplicates(["interval_end_utc", "native_index"], keep="first"))
    imerg = hourly_imerg(imerg).dropna(how="all")
    persiann = pd.read_parquet(P1 / "persiann_hourly_features.parquet")
    if (RAW2 / "persiann").is_dir():
        additional, _ = read_persiann(RAW2, grid)
        persiann = pd.concat([persiann, additional]).drop_duplicates(["interval_end_utc", "persiann_pixel_id"])
    persiann = persiann.pivot(index="interval_end_utc", columns="persiann_pixel_id", values="persiann_rain_60m_mm")
    study = StudyPixels(grid, RAW / "water_history/seasonality.tif", RAW / "phase1/worldcover_2021_mumbai.tif")
    domain = Domain(study, grid.drain_density_km_km2)
    grid["routing_land_pixels"] = domain.cell_counts
    grid["eligibility"] = np.select(
        [grid.routing_land_pixels.lt(MIN_PIXELS), grid.dem_coverage_estimate.lt(.8),
         grid.reference_known_fraction.fillna(0).lt(.6), grid[FEATURES["C"][len(RAIN):]].isna().any(axis=1)],
        ["insufficient_ordinarily_dry_land", "insufficient_dem", "insufficient_water_reference",
         "missing_static_features"], default="eligible")
    parquet(OUT / "geography.parquet", grid)
    parquet(OUT / "imerg_hourly.parquet", imerg)
    parquet(OUT / "persiann_hourly.parquet", persiann)
    raw_inputs = sorted(path for path in RAW2.rglob("*") if path.is_file())
    inputs = [P1 / "inventory.json", P1 / "quality_report.json", P1 / "leakage_report.json", DRAINS,
              RAW / "water_history/seasonality.tif", RAW / "phase1/worldcover_2021_mumbai.tif",
              P1.parent / "copernicus_mumbai.tif", *raw_inputs]
    write_json(OUT / "inputs.json", {
        "input_sha256": {path.relative_to(ROOT).as_posix(): digest(path) for path in inputs},
        "prepared_sha256": {file: digest(OUT / file) for file in
                            ("geography.parquet", "imerg_hourly.parquet", "persiann_hourly.parquet")},
        "existing_drain_geometries": drain_count, "routing_tiles_90m": domain.n,
        "eligible_cells": int(grid.eligibility.eq("eligible").sum()),
        "cell_eligibility_counts": grid.eligibility.value_counts().to_dict(),
        "imerg_complete_hours": int(imerg.notna().all(axis=1).sum()),
        "persiann_complete_hours": int(persiann.notna().all(axis=1).sum()),
    })
    return domain


def load_domain():
    grid = gpd.read_parquet(OUT / "geography.parquet").reset_index(drop=True)
    return Domain(StudyPixels(grid, RAW / "water_history/seasonality.tif",
                              RAW / "phase1/worldcover_2021_mumbai.tif"), grid.drain_density_km_km2)


@dataclass
class Scenario:
    source: str
    hourly: pd.DataFrame
    event: str = ""
    partition: str = ""

    @property
    def start(self):
        return self.hourly.index[0] - HOUR

    @property
    def end(self):
        return self.hourly.index[-1]

    @property
    def name(self):
        return f"{self.source}_{self.start:%Y%m%dT%H%MZ}"


def scenario_inventory(archives):
    scenarios = []
    for archive in archives.values():
        complete = archive.hourly.dropna()
        ids = complete.index.to_series().diff().ne(HOUR).cumsum()
        scenarios.extend(Scenario(archive.source, run) for _, run in complete.groupby(ids) if len(run) >= 6)
    scenarios.sort(key=lambda scenario: scenario.start)
    until = pd.Timestamp("1900-01-01", tz="UTC")
    for scenario in scenarios:
        if scenario.start - until > GROUP_GAP:
            event = f"event_{scenario.start:%Y%m%dT%H%MZ}"
        until = max(scenario.end, until)
        scenario.event = event
    for _, members in groupby(scenarios, key=lambda scenario: scenario.event):
        members = list(members)
        end = max(item.end for item in members)
        part = "fit" if end < FIT_END else "tune" if end < TUNING_END else "calibrate" if end < DEVELOPMENT_END else "test"
        for item in members:
            item.partition = part
    return scenarios


def proxy_partitions():
    proxy = pd.read_parquet(P1 / "dataset_b_retrospective.parquet")
    return proxy, proxy[["pass_id", "target_utc"]].drop_duplicates().assign(
        partition=lambda rows: np.where(rows.pass_id.isin(CALIBRATION_PASSES), "calibrate", "held_out"))


def simulation_proxy(domain, archives, parameters, partition):
    proxy, passes = proxy_partitions()
    assets = pd.read_parquet(P1 / "opera_assets.parquet").query("selected")
    archive = archives[PERSIANN]
    results = []
    details = []
    for overpass in passes.query("partition == @partition").itertuples():
        target = overpass.target_utc
        ends = pd.date_range(end=target.ceil("h"), periods=7, freq="h")
        hourly = archive.hourly.reindex(ends)
        if hourly.isna().any().any():
            details.append({"pass_id": overpass.pass_id, "status": "incomplete_exact_time_forcing"})
            continue
        flags = opera_flags(domain.study, SOURCES, assets[assets.pass_id.eq(overpass.pass_id)])
        valid = flags[0] ^ flags[1]
        observations = proxy[proxy.pass_id.eq(overpass.pass_id)].set_index("cell_id")
        ids = domain.study.grid.cell_id
        indices = ids[ids.isin(observations.index)]
        observed = observations.reindex(indices).temporary_water_proxy.to_numpy(dtype=int)
        forcing = domain.force(hourly, archive.mapping)
        for key, candidate in parameters.items():
            levels, audit = simulate(domain, hourly, forcing, candidate, [target])
            fractions = pd.Series(domain.inundated_fraction(levels[target], FLOOD_DEPTH_M, valid), index=ids)
            fractions = fractions.reindex(indices).dropna()
            actual = observations.reindex(fractions.index).temporary_water_proxy.to_numpy(dtype=int)
            results.append({
                "parameter_id": key, "pass_id": overpass.pass_id, "target_utc": target.isoformat(),
                "rows": len(fractions), "phase1_proxy_rows": len(observed),
                "observed_fraction_positive": float(actual.mean()),
                "simulated_fraction_positive": float(fractions.ge(WATER_FRACTION).mean()),
                "average_precision": float(average_precision_score(actual, fractions)),
                "f1": float(f1_score(actual, fractions.ge(WATER_FRACTION), zero_division=0)),
                "abs_mass_residual_m3": abs(audit["residual_m3"]),
            })
        details.append({"pass_id": overpass.pass_id, "status": "compared", "target_utc": target.isoformat()})
    return results, details


def calibrated_candidates(domain, archives):
    results, calls = simulation_proxy(domain, archives, CANDIDATES, "calibrate")
    if not results:
        raise ValueError("No calibration overpass has forcing to its exact sensing instant.")
    scores = pd.DataFrame(results).groupby("parameter_id")[["average_precision", "f1"]].mean()
    scores = scores.sort_values(["average_precision", "f1"], ascending=False)
    selected = list(dict.fromkeys([*scores.index[:2], "P0", *scores.index]))[:3]
    write_json(OUT / "simulation_calibration.json", {
        "method": "Select three of five by mean per-overpass footprint AP, tie-break F1, retain P0 reference.",
        "space_support": "OPERA valid non-conflicting pixels on the common Phase 1 ordinarily dry land mask",
        "selected_candidates": selected, "calibration_overpasses": calls, "results": results,
        "untouched_holdouts": proxy_partitions()[1].query("partition == 'held_out'").pass_id.tolist(),
    })
    return {key: CANDIDATES[key] for key in selected}


def records(domain, scenario, archive, parameter_id, levels):
    grid = domain.study.grid
    positions = np.flatnonzero(grid.eligibility.eq("eligible"))
    ids = grid.cell_id.iloc[positions].to_numpy()
    rain = feature_frames(scenario.hourly)
    native_columns = scenario.hourly.columns.get_indexer(archive.mapping.reindex(ids))
    output = []
    # At least four hours of antecedent forcing, keep hourly short runs and thin long runs.
    stride = 2 if len(scenario.hourly) > 24 else 1
    for issue in scenario.hourly.index[3:-1:stride]:
        target = issue + HORIZON_DELTA
        features = {name: frame.loc[issue].to_numpy()[native_columns] for name, frame in rain.items()}
        current = domain.inundated_fraction(levels[issue], FLOOD_DEPTH_M)[positions] >= WATER_FRACTION
        future = domain.inundated_fraction(levels[target], FLOOD_DEPTH_M)[positions] >= WATER_FRACTION
        output.append(pd.DataFrame({
            "cell_id": ids, "scenario_id": scenario.name, "parent_event_id": scenario.event,
            "parameter_id": parameter_id, "partition": scenario.partition, "issue_utc": issue,
            "target_utc": target, "rain_feature_end_utc": issue, "rain_feature_start_utc": issue - 3 * HOUR,
            "scenario_source": archive.source, "label_source": PROVENANCE, LABEL: future,
            "simulated_state_at_issue": current, **features,
        }))
    return pd.concat(output, ignore_index=True)


def assert_dataset(frame):
    keys = ["cell_id", "scenario_id", "parameter_id", "issue_utc"]
    if not frame.target_utc.sub(frame.issue_utc).eq(HORIZON_DELTA).all() or frame.duplicated(keys).any():
        raise ValueError("Training rows must be unique and target exactly t + 60 minutes.")
    if (not frame.rain_feature_end_utc.le(frame.issue_utc).all()
            or not frame.rain_feature_end_utc.sub(frame.rain_feature_start_utc).eq(3 * HOUR).all()
            or not np.isfinite(frame[FEATURES["C"]].to_numpy()).all()
            or not frame.label_source.eq(PROVENANCE).all()):
        raise ValueError("Invalid input availability, common feature coverage, or target provenance.")
    if (frame.groupby("parent_event_id").partition.nunique().gt(1).any()
            or frame.groupby("scenario_id").partition.nunique().gt(1).any()
            or frame.loc[frame.parameter_id.isin(HELD_OUT), "partition"].ne("test").any()):
        raise ValueError("A storm, scenario or held-out parameter leaked across partitions.")
    spans = frame.groupby("parent_event_id").agg(start=("rain_feature_start_utc", "min"),
                                                end=("target_utc", "max")).sort_values("start")
    if spans.start.sub(spans.end.shift()).le(GROUP_GAP).any():
        raise ValueError("Separate parent events violate the 72-hour separation.")


def regime(peak):
    return np.select([peak == 0, peak < 5, peak < 15, peak < 30],
                     ["dry", "light", "moderate", "heavy"], default="highest_observed_30plus")


def sensitivity(domain, archives, scenarios):
    strongest = max(scenarios, key=lambda item: item.hourly.max().max())
    strongest_at = strongest.hourly.max(axis=1).idxmax()
    window = strongest.hourly.loc[strongest_at - 5 * HOUR:strongest_at + 2 * HOUR]
    forcing = domain.force(window, archives[strongest.source].mapping)
    nominal = CANDIDATES["P0"]
    knobs = {f"{key}_{side}": replace(nominal, **{key: getattr(candidate, key)})
             for key in asdict(nominal) for side, candidate in (("P1", CANDIDATES["P1"]), ("P2", CANDIDATES["P2"]))}
    output = {}
    reference = None
    reference_labels = None
    for key, params in {"reference": nominal, "half_timestep": nominal, **knobs}.items():
        step = STEP_SECONDS // 2 if key == "half_timestep" else STEP_SECONDS
        depths, audit = simulate(domain, window, forcing, params, seconds=step)
        footprint = np.array([[domain.inundated_fraction(depth, threshold)
                               for depth in depths.values()] for threshold in DEPTHS_M])
        counts = (footprint >= WATER_FRACTION).sum(axis=2)
        output[key] = {"peak_flooded_cells": dict(zip(map(str, DEPTHS_M), counts.max(axis=1).tolist())),
                       "sum_flooded_cell_hours": dict(zip(map(str, DEPTHS_M), counts.sum(axis=1).tolist())),
                       "peak_depth_m": float(max(depth.max() for depth in depths.values())),
                       "parameters": asdict(params), "mass_balance": audit, "step_seconds": step}
        if key == "reference":
            reference = np.stack(list(depths.values()))
            reference_labels = footprint[DEPTHS_M.index(FLOOD_DEPTH_M)] >= WATER_FRACTION
        if key == "half_timestep":
            difference = np.abs(reference - np.stack(list(depths.values())))
            alternate = footprint[DEPTHS_M.index(FLOOD_DEPTH_M)] >= WATER_FRACTION
            output[key]["routing_depth_abs_diff_m"] = {"mean": float(difference.mean()),
                                                       "p95": float(np.quantile(difference, .95)),
                                                       "max": float(difference.max())}
            output[key]["classification_at_2cm"] = {
                "agree": float((alternate == reference_labels).mean()),
                "positive_iou": float((alternate & reference_labels).sum() / (alternate | reference_labels).sum()),
                "changed_cell_hours": int((alternate != reference_labels).sum()),
            }
    write_json(OUT / "sensitivity.json", {
        "scenario_id": strongest.name, "window_start_utc": (window.index[0] - HOUR).isoformat(),
        "window_end_utc": window.index[-1].isoformat(), "method": "one factor at a time; local sensitivity",
        "results": output,
    })


def build(domain):
    archives = read_archives()
    scenarios = scenario_inventory(archives)
    calibrated = calibrated_candidates(domain, archives)
    table_rows, receipts, diagnostics = [], [], []
    for item in scenarios:
        archive = archives[item.source]
        forcing = domain.force(item.hourly, archive.mapping)
        parameters = {**calibrated, **HELD_OUT} if item.partition == "test" else calibrated
        print(item.partition, item.name, len(item.hourly), "hours", flush=True)
        for key, candidate in parameters.items():
            levels, audit = simulate(domain, item.hourly, forcing, candidate)
            rows = records(domain, item, archive, key, levels)
            table_rows.append(rows)
            diagnostics.append({"scenario_id": item.name, "parameter_id": key, **audit})
            receipts.append({
                "scenario_id": item.name, "parent_event_id": item.event, "partition": item.partition,
                "source": item.source, "type": "historical_observed_rainfall", "start_utc": item.start.isoformat(),
                "end_utc": item.end.isoformat(), "hours": len(item.hourly), "parameter_id": key,
                "random_seed": None, "method": "complete contiguous native fields; uniform rate within each hour",
                "native_resolution_deg": archive.native_resolution_deg,
                "native_peak_mm_per_h": float(item.hourly.max().max()), "samples": len(rows),
                "positive": int(rows[LABEL].sum()), "negative": int((~rows[LABEL]).sum()),
            })
    frame = pd.concat(table_rows, ignore_index=True)
    static = domain.study.grid[["cell_id", "spatial_block_id", *FEATURES["C"][len(RAIN):]]]
    frame = frame.merge(static, on="cell_id", validate="many_to_one")
    frame[FEATURES["C"]] = frame[FEATURES["C"]].astype("float32")
    assert_dataset(frame)
    assert_satellite_isolation(frame)
    parquet(OUT / SIM_LABEL, frame)
    parquet(OUT / "scenarios.parquet", pd.DataFrame(receipts))
    write_json(OUT / "mass_balance.json", diagnostics)
    write_json(OUT / "dataset_provenance.json", {
        "schema": DATASET_SCHEMA, "sha256": digest(OUT / SIM_LABEL), "source": PROVENANCE,
        "observation_contract": "observation-time cutoff with hindsight products; original delivery unknown",
        "horizon_minutes": 60, "ponding_depth_m": FLOOD_DEPTH_M, "minimum_inundated_area_fraction": WATER_FRACTION,
        "no_synthetic_rainfall": True, "rows": len(frame), "positives": int(frame[LABEL].sum()),
        "negatives": int((~frame[LABEL]).sum()), "independent_events": frame.parent_event_id.nunique(),
        "rainfall_scenarios": len(scenarios), "parameter_runs": len(receipts), "features": FEATURES,
        "new_flood_at_target": int((frame[LABEL] & ~frame.simulated_state_at_issue).sum()),
        "persisting_at_target": int((frame[LABEL] & frame.simulated_state_at_issue).sum()),
        "by_partition": frame.groupby("partition", sort=False).agg(
            rows=(LABEL, "size"), positives=(LABEL, "sum"), events=("parent_event_id", "nunique")
        ).to_dict(orient="index"),
    })
    write_json(OUT / "leakage_report.json", {
        "exact_horizon_and_valid_keys": "passed", "common_finite_feature_allowlist": FEATURES,
        "parent_event_and_scenario_partition_disjoint": "passed", "held_out_parameter_isolation": "passed",
        "minimum_parent_gap_hours": 72, "issue_time_cutoff": "passed",
        "historical_original_rainfall_delivery": "unknown; retrospective proxy only",
        "held_out_proxy_passes_excluded_from_fitting": "all held-out proxy dates and August event occur in test",
    })
    sensitivity(domain, archives, scenarios)
    evaluated, calls = simulation_proxy(domain, archives, calibrated, "held_out")
    write_json(OUT / "simulation_satellite_held_out.json", {"results": evaluated, "overpasses": calls})


def assert_satellite_isolation(frame):
    _, passes = proxy_partitions()
    # Use whole rainfall forcing support, including pre-feature warm-up and future simulation steps.
    spans = (frame.loc[frame.partition.ne("test")]
             .groupby("scenario_id").agg(start=("rain_feature_start_utc", "min"), end=("target_utc", "max")))
    spans["start"] = pd.to_datetime(spans.index.str.rsplit("_", n=1).str[-1], format="%Y%m%dT%H%MZ", utc=True)
    # The final modeled hour can be skipped by the two-hour output stride.
    end_upper_bound = spans.end + HOUR
    for target in passes.query("partition == 'held_out'").target_utc:
        if (spans.start.le(target + GROUP_GAP) & end_upper_bound.ge(target - GROUP_GAP)).any():
            raise ValueError("A development forcing window overlaps a reserved OPERA period.")
