import argparse
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import joblib
import numpy as np
import pandas as pd
from sklearn import __version__ as sklearn_version
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier
from threadpoolctl import threadpool_limits

from .common import (DRAIN_FEATURES, FEATURES, HORIZON, MODELS, PROCESSED, RAIN_FEATURES,
                     RAW, ROOT, TERRAIN_FEATURES, WINDOWS, atomic_output, digest, read_json, write_json)
from .process import provenance
from .evaluation import best_f1_threshold, evaluate_scores, metrics, onset_report, persistence_scores
from .weather import GFS_FEATURE, ROOT as WEATHER, issue_time_hours

LABELS = RAW / "labels/observations.csv"
GENERATED_LABELS = PROCESSED / "labels/observations.csv"
ARCHIVE = RAW / "rainfall/archive.parquet"
CURRENT = RAW / "rainfall/current.parquet"
STEPS = pd.Timedelta(minutes=30)
TARGET = pd.Timedelta(minutes=HORIZON)


class Unavailable(ValueError):
    """Known data prerequisite failure."""


def utc(series, label, aligned=False):
    try:
        if not series.astype(str).str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$", regex=True).all():
            raise ValueError
        values = pd.to_datetime(series, utc=True, format="mixed")
        if values.isna().any() or (aligned and not values.eq(values.dt.floor("30min")).all()):
            raise ValueError
    except (ValueError, TypeError):
        raise Unavailable(f"{label} must contain explicit timezone-aware timestamps"
                          + (" on half-hour boundaries" if aligned else "")) from None
    return values


def required(path):
    if not path.is_file():
        raise Unavailable(f"Missing {path.relative_to(ROOT).as_posix()}")
    return path


def check_fields(frame, expected, name):
    missing = set(expected) - set(frame)
    if frame.empty or missing:
        raise Unavailable(f"{name} requires nonempty data and columns: {', '.join(expected)}")


def observation_path():
    if not LABELS.exists() and GENERATED_LABELS.exists():
        sidecar = read_json(required(GENERATED_LABELS.with_suffix(".json")))
        if (sidecar["grid_sha256"] != digest(required(PROCESSED / "grid.parquet"))
                or sidecar["output_sha256"] != digest(GENERATED_LABELS)):
            raise Unavailable("Normalized labels differ from their grid or receipt. Rerun label normalization.")
        return GENERATED_LABELS
    return required(LABELS)


def label_rows():
    frame = pd.read_csv(observation_path(), dtype={"event_id": str, "cell_id": str})
    strings = ["cell_id", "event_id", "source", "geometry_ref", "limitations", "coverage_basis"]
    check_fields(frame, strings + ["observed_at", "flooded", "confidence", "review_status"], "Labels")
    if (frame[strings].fillna("").apply(lambda column: column.str.strip().eq("")).any().any()
            or not frame.flooded.isin([0, 1]).all()
            or not frame.review_status.eq("verified").all()
            or not frame.confidence.isin(["high", "medium"]).all()):
        raise Unavailable("Labels need verified review, medium/high confidence, a source, geometry reference, explicit coverage and binary observations")
    frame["observed_at"] = utc(frame.observed_at, "Label times", aligned=True)
    if "available_at" in frame:
        known = frame.available_at.notna()
        available = pd.Series(pd.NaT, index=frame.index, dtype="datetime64[ns, UTC]")
        available.loc[known] = utc(frame.loc[known, "available_at"], "Flood observation availability")
        if available.lt(frame.observed_at).any():
            raise Unavailable("A flood observation cannot be available before it was measured")
        frame["available_at"] = available
    if frame.duplicated(["cell_id", "observed_at"]).any():
        raise Unavailable("Duplicate cell–observation times")
    frame["issue_utc"] = frame.observed_at - TARGET
    return frame


def read_rain(path, product, expected_mapping=None, expected_grid=None):
    frame = pd.read_parquet(required(path))
    check_fields(frame, ["cell_id", "end_utc", "available_utc", "rain_mm", "product_id"], "Rainfall")
    frame["end_utc"] = utc(frame.end_utc, "Rain interval end", aligned=True)
    frame["available_utc"] = utc(frame.available_utc, "Rain availability")
    frame["rain_mm"] = pd.to_numeric(frame.rain_mm, errors="coerce")
    if (frame.cell_id.isna().any() or not frame["product_id"].eq(product).all()
            or not np.isfinite(frame.rain_mm).all() or (frame.rain_mm < 0).any()
            or (frame.end_utc > frame.available_utc).any()
            or frame.duplicated(["cell_id", "end_utc"]).any()):
        raise Unavailable("Rainfall needs the approved product, valid depths, unique intervals and availability at or after interval end")
    if "mapping_id" in frame and (frame.mapping_id.isna().any() or frame.mapping_id.nunique() != 1
                                  or not frame.mapping_id.astype("string").str.fullmatch(r"[0-9a-f]{64}").all()):
        raise Unavailable("Rainfall requests one consistent station-to-cell mapping")
    if expected_mapping and ("mapping_id" not in frame or frame.mapping_id.iloc[0] != expected_mapping):
        raise Unavailable("Live station mapping differs from the historical training inputs")
    if expected_grid and "mapping_id" in frame and (
            "grid_sha256" not in frame or not frame.grid_sha256.eq(expected_grid).all()):
        raise Unavailable("Gauge data was mapped to a different study grid")
    return frame.set_index(["cell_id", "end_utc"]).sort_index()


def rain_features(rows, rain, lag_minutes):
    end = rows.issue_utc - pd.Timedelta(minutes=lag_minutes)
    amounts = []
    for step in range(max(WINDOWS)):
        keys = pd.MultiIndex.from_arrays([rows.cell_id, end - STEPS * step],
                                         names=["cell_id", "end_utc"])
        aligned = rain.reindex(keys).reset_index(drop=True)
        amounts.append(aligned.rain_mm.where(aligned.available_utc.le(rows.issue_utc.reset_index(drop=True))))
    intervals = np.column_stack(amounts)
    data = {name: np.sum(intervals[:, :count], axis=1) for name, count in zip(RAIN_FEATURES, WINDOWS)}
    data["rain_peak_3h_mm_per_h"] = np.max(intervals[:, :6], axis=1) * 2
    data["rain_change_30m_mm"] = intervals[:, 0] - intervals[:, 1]
    return pd.DataFrame(data, index=rows.index)


def approved_evidence():
    metadata = read_json(required(PROCESSED / "metadata.json"))
    grid_path = required(PROCESSED / "grid.parquet")
    if metadata["grid"]["sha256"] != digest(grid_path):
        raise Unavailable("Processed grid changed. Run preprocessing again.")
    if metadata["grid"]["boundary"] != "supplied boundary":
        raise Unavailable("Prediction and training require an approved municipal boundary")
    records = provenance()
    inputs = metadata["inputs"]
    checks = {
        "boundary": ["data/raw/boundary/mumbai.geojson"],
        "terrain": [name for name in inputs if name == "data/raw/terrain/dem.tif"
                    or name.startswith("data/raw/terrain/copernicus/")
                    or name == "data/processed/copernicus_mumbai.tif"],
        "drainage": ["drainage_data/storm_water_drains.geojson", "drainage_data/storm_water_manholes.geojson"],
    }
    for kind, sources in checks.items():
        record = records.get(kind, {})
        hashes = {name: inputs.get(name) for name in sources}
        if (record.get("review_status") != "verified" or not record.get("source")
                or not record.get("access_terms") or not record.get("valid_from_utc")
                or record.get("sha256") != hashes or not all(hashes.values())
                or any(not (ROOT / name).is_file() or digest(ROOT / name) != value for name, value in hashes.items())):
            raise Unavailable(f"{kind.title()} provenance, validity dates, and input hashes require verification")
    if (not checks["terrain"] or records["terrain"].get("vertical_units") != "m"
            or not records["terrain"].get("vertical_datum")):
        raise Unavailable("Terrain vertical units and datum require verification")
    rain = records.get("issue_rain", {})
    lag = rain.get("lag_minutes")
    if (rain.get("review_status") != "verified" or not rain.get("source") or not rain.get("access_terms")
            or not rain.get("product_id") or not rain.get("availability_evidence")
            or type(lag) is not int or lag not in (0, 30, 60)):
        raise Unavailable("Provide a verified issue-time rainfall product and a fixed 0, 30 or 60 minute data lag")
    if "imerg" in rain["product_id"].lower():
        raise Unavailable("IMERG is available here for retrospective inspection; this pipeline requires a lower-latency feed")
    return metadata, records


def assemble(rows, rain, grid, lag, features=FEATURES, forecast=None):
    merged = rows.merge(grid[["cell_id", *[name for name in FEATURES if name not in RAIN_FEATURES],
                               "dem_coverage_estimate"]], on="cell_id", how="left", validate="many_to_one")
    merged[RAIN_FEATURES] = rain_features(merged, rain, lag)
    if GFS_FEATURE in features:
        merged[GFS_FEATURE] = merged.issue_utc.map(forecast or {}).astype(float)
    complete = np.isfinite(merged[features]).all(axis=1) & merged.dem_coverage_estimate.ge(.8)
    return merged, complete


def partitions(frame):
    spans = frame.groupby("event_id").agg(start=("issue_utc", "min"), end=("observed_at", "max"))
    spans = spans.sort_values("start")
    if len(spans) < 6:
        raise Unavailable("Need at least six independent periods, including two validation and two test periods")
    if (spans.start - pd.Timedelta(hours=25) <= spans.end.shift()).iloc[1:].any():
        raise Unavailable("Periods must be disjoint and separated by more than 25 hours for antecedent rainfall")
    reserved = max(2, int(np.ceil(len(spans) * .2)))
    latest_year = spans.start.dt.tz_convert("Asia/Kolkata").dt.year.max()
    later = spans[spans.start.dt.tz_convert("Asia/Kolkata").dt.year.eq(latest_year)]
    earlier = spans.drop(later.index)
    # If there is enough class coverage, test on the entire most recent monsoon year.
    if len(later) >= 2 and len(earlier) >= 4:
        validation_count = max(2, int(np.ceil(len(earlier) * .25)))
        groups = (earlier.index[:-validation_count], earlier.index[-validation_count:], later.index)
        parts = [frame[frame.event_id.isin(group)].copy() for group in groups]
        if all(len(group) >= 2 and part.flooded.nunique() == 2 for group, part in zip(groups, parts)):
            return parts
    groups = np.split(spans.index.to_numpy(), [len(spans) - 2 * reserved, len(spans) - reserved])
    parts = [frame[frame.event_id.isin(group)].copy() for group in groups]
    if any(len(group) < 2 for group in groups) or any(part.flooded.nunique() != 2 for part in parts):
        raise Unavailable("Every partition needs at least two periods and both observed classes")
    return parts


def candidate_models(external_boosters):
    candidates = {
        "logistic_regression": [make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=1000, class_weight="balanced"))
                                for c in (.1, 1.0, 10.0)],
        "decision_tree": [DecisionTreeClassifier(max_depth=depth, min_samples_leaf=8, class_weight="balanced", random_state=42)
                          for depth in (3, 6)],
        "random_forest": [RandomForestClassifier(n_estimators=200, min_samples_leaf=leaf, class_weight="balanced_subsample",
                                                  random_state=42, n_jobs=2) for leaf in (5, 15)],
        "gradient_boosting": [HistGradientBoostingClassifier(max_leaf_nodes=nodes, class_weight="balanced",
                                                            random_state=42, early_stopping=False) for nodes in (7, 15)],
    }
    if external_boosters:
        try:
            from catboost import CatBoostClassifier
            from lightgbm import LGBMClassifier
            from xgboost import XGBClassifier
        except ImportError as error:
            raise Unavailable("Install XGBoost, LightGBM and CatBoost to use --external-boosters") from error
        candidates.update(
            xgboost=[XGBClassifier(max_depth=depth, n_estimators=150, random_state=42, n_jobs=2) for depth in (3, 5)],
            lightgbm=[LGBMClassifier(num_leaves=leaves, n_estimators=150, class_weight="balanced", random_state=42,
                                     n_jobs=2, verbosity=-1) for leaves in (7, 15)],
            catboost=[CatBoostClassifier(depth=depth, iterations=150, auto_class_weights="Balanced", random_seed=42,
                                         verbose=False, thread_count=2, allow_writing_files=False) for depth in (3, 5)],
        )
    return candidates


def train(spatial_holdout=None, with_gfs=False, external_boosters=False):
    labels = label_rows()
    required(ARCHIVE)
    metadata, records = approved_evidence()
    rain_record = records["issue_rain"]
    grid = pd.read_parquet(PROCESSED / "grid.parquet", columns=["cell_id", *[name for name in FEATURES if name not in RAIN_FEATURES], "dem_coverage_estimate"])
    if not labels.cell_id.isin(grid.cell_id).all():
        raise Unavailable("Labels refer to cells outside the processed study area")
    validity = utc(pd.Series([records[key]["valid_from_utc"] for key in ["boundary", "terrain", "drainage"]]), "Layer validity")
    if labels.issue_utc.min() < validity.max():
        raise Unavailable("Static layers must be documented as representative of the full modeled period")
    rain = read_rain(ARCHIVE, rain_record["product_id"], expected_grid=metadata["grid"]["sha256"])
    features, rain_columns = list(FEATURES), list(RAIN_FEATURES)
    forecast = point = None
    snapshots = []
    if with_gfs:
        snapshots = sorted((WEATHER / "snapshots").glob("*.json"))
        try:
            forecast, point = issue_time_hours(read_json(path) for path in snapshots)
        except (ValueError, KeyError, OSError) as error:
            raise Unavailable(f"Invalid named-run weather archive: {error}") from error
        if not forecast:
            raise Unavailable("No exact GFS windows with actual receipts are archived for this forecast profile")
        features.append(GFS_FEATURE)
        rain_columns.append(GFS_FEATURE)
    frame, complete = assemble(labels, rain, grid, rain_record["lag_minutes"], features, forecast)
    training, validation, test = partitions(frame)
    geo_test = None
    holdout_cells = set()
    if spatial_holdout is not None:
        holdout_cells = set(spatial_holdout.read_text(encoding="utf-8-sig").split())
        if not holdout_cells or not holdout_cells.issubset(set(grid.cell_id)):
            raise Unavailable("Spatial holdout must contain valid grid IDs, one per line")
        training = training[~training.cell_id.isin(holdout_cells)]
        validation = validation[~validation.cell_id.isin(holdout_cells)]
        geo_test = test[test.cell_id.isin(holdout_cells) & complete.loc[test.index]]
        if geo_test.event_id.nunique() < 2 or geo_test.flooded.nunique() != 2:
            raise Unavailable("Spatial holdout requires complete inputs and both classes across two or more periods")
    coverage = {}
    proposed = {"train": training, "validation": validation, "test": test}
    for name, part in proposed.items():
        coverage[name] = {str(event): {"observed_rows": len(rows),
                                       "scored_rows": int(complete.loc[rows.index].sum())}
                          for event, rows in part.groupby("event_id")}
    training, validation, test = (part[complete.loc[part.index]] for part in proposed.values())
    if any(part.event_id.nunique() < 2 or part.flooded.nunique() != 2
           for part in (training, validation, test)):
        raise Unavailable("Each split needs both observed classes across two or more periods with complete inputs")
    candidates = {}
    validation_results, thresholds = {}, {}
    rain_feature = "rain_60m_mm"
    rain_threshold = best_f1_threshold(validation.flooded, validation[rain_feature])
    rain_alerts = (test[rain_feature] >= rain_threshold).astype(float)
    validation_results["rainfall_threshold"] = metrics(validation.flooded,
                                                       (validation[rain_feature] >= rain_threshold).astype(float), .5)
    for name, options in candidate_models(external_boosters).items():
        for model in options:
            with threadpool_limits(limits=2):
                model.fit(training[features], training.flooded)
                scores = model.predict_proba(validation[features])[:, 1]
            threshold = best_f1_threshold(validation.flooded, scores)
            result = metrics(validation.flooded, scores, threshold)
            if name not in candidates or result["average_precision"] > validation_results[name]["average_precision"]:
                candidates[name], thresholds[name], validation_results[name] = model, threshold, result
    selected = max(candidates, key=lambda name: validation_results[name]["average_precision"])
    results, all_scores, mapped_test = {}, {}, None
    for name, model in candidates.items():
        all_scores[name] = model.predict_proba(test[features])[:, 1]
        results[name], mapped = evaluate_scores(test, all_scores[name], thresholds[name])
        if name == selected:
            mapped_test = mapped
    results["rainfall_threshold"] = metrics(test.flooded, rain_alerts, .5)
    prevalence = float(training.flooded.mean())
    results["training_prevalence"] = metrics(test.flooded, np.full(len(test), prevalence), .5)
    frequency = training.groupby("cell_id").flooded.mean()
    frequency_scores = validation.cell_id.map(frequency).fillna(prevalence)
    frequency_threshold = best_f1_threshold(validation.flooded, frequency_scores)
    validation_results["historical_cell_frequency"] = metrics(validation.flooded, frequency_scores, frequency_threshold)
    results["historical_cell_frequency"] = metrics(test.flooded, test.cell_id.map(frequency).fillna(prevalence), frequency_threshold)
    restricted = {}
    for name, columns in (("rainfall_only", rain_columns),
                          ("rainfall_and_terrain", rain_columns + TERRAIN_FEATURES),
                          ("rainfall_and_drainage", rain_columns + DRAIN_FEATURES)):
        comparison = clone(candidates[selected]).fit(training[columns], training.flooded)
        threshold = best_f1_threshold(validation.flooded, comparison.predict_proba(validation[columns])[:, 1])
        restricted[name], _ = evaluate_scores(test, comparison.predict_proba(test[columns])[:, 1], threshold)
    persistence = persistence_scores(test, labels)
    known = persistence.notna()
    if known.any():
        matched = test.loc[known]
        persistence_comparison = {
            "persistence": metrics(matched.flooded, persistence.loc[known], .5),
            "rainfall_threshold": metrics(matched.flooded, rain_alerts.loc[known], .5),
            **{name: metrics(matched.flooded, scores[known.to_numpy()], thresholds[name])
               for name, scores in all_scores.items()},
        }
    else:
        persistence_comparison = {}
    geo_metrics = None
    if geo_test is not None:
        probabilities = candidates[selected].predict_proba(geo_test[features])[:, 1]
        geo_metrics, _ = evaluate_scores(geo_test, probabilities, thresholds[selected])
    held_out_labels = labels[labels.event_id.isin(proposed["test"].event_id)]
    spatial = mapped_test.groupby("cell_id").agg(rows=("flooded", "size"), observed_floods=("flooded", "sum"),
                                                predicted_floods=("predicted", "sum"), mean_probability=("score", "mean"))
    spatial["errors"] = mapped_test.assign(error=mapped_test.flooded.ne(mapped_test.predicted)).groupby("cell_id").error.sum()
    version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    directory = MODELS / version
    directory.mkdir(parents=True)
    model_path = directory / "model.joblib"
    atomic_output(model_path, lambda output: joblib.dump(candidates[selected], output))
    atomic_output(directory / "spatial.parquet", spatial.reset_index().to_parquet)
    report = {
        "status": "held_out_event_evaluation", "version": version, "selected": selected,
        "threshold": thresholds[selected], "validation": validation_results, "test": results,
        "training": {name: metrics(training.flooded, model.predict_proba(training[features])[:, 1], thresholds[name])
                     for name, model in candidates.items()},
        "selected_parameters": {key: value for key, value in candidates[selected].get_params().items()
                                if value is None or type(value) in (str, int, bool) or
                                (type(value) is float and np.isfinite(value))},
        "rainfall_threshold_mm": rain_threshold, "ablation": restricted,
        "persistence": {"available_rows": int(known.sum()), "total_test_rows": len(test),
                        "matched_test": persistence_comparison},
        "onset": onset_report(mapped_test, held_out_labels),
        "input_coverage": coverage,
        "geographic_holdout": {"cell_ids": sorted(holdout_cells), "metrics": geo_metrics},
        "splits": {name: {"events": sorted(part.event_id.unique()), "rows": len(part),
                          "first_issue": part.issue_utc.min().isoformat(), "last_target": part.observed_at.max().isoformat()}
                   for name, part in zip(["train", "validation", "test"], [training, validation, test])},
        "grid_sha256": metadata["grid"]["sha256"], "model_sha256": digest(model_path),
        "labels_sha256": digest(observation_path()), "archive_sha256": digest(ARCHIVE),
        "static_evidence_sha256": digest(required(RAW / "provenance.json")),
        "product_id": rain_record["product_id"], "lag_minutes": rain_record["lag_minutes"],
        "rainfall_mapping_id": rain.mapping_id.iloc[0] if "mapping_id" in rain else None,
        "features": features, "scikit_learn": sklearn_version, "forecast_horizon_minutes": HORIZON,
        "forecast_point": point, "forecast_snapshots": {path.name: digest(path) for path in snapshots},
        "limitations": "Event bootstrap uncertainty is unstable with few events. Scores apply to the sampled coverage and reported periods. Deployment performance remains unestablished.",
    }
    write_json(directory / "evaluation.json", report)
    write_json(MODELS / "active.json", {"version": version})
    print(f"Evaluated {selected} on held-out periods. Version {version}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train and evaluate versioned baseline models.")
    parser.add_argument("--spatial-holdout", type=Path, help="Predeclared test cell IDs, one per line")
    parser.add_argument("--with-gfs", action="store_true", help="Require exact named-run GFS rainfall available by issue")
    parser.add_argument("--external-boosters", action="store_true", help="Include installed XGBoost, LightGBM and CatBoost")
    args = parser.parse_args()
    try:
        train(args.spatial_holdout, args.with_gfs, args.external_boosters)
    except Unavailable as error:
        raise SystemExit(f"Training unavailable: {error}") from None

