"""Artifact-only inference. This module has no hydrology or offline training dependency."""

import argparse
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
import re

import joblib
import numpy as np
import pandas as pd

from ..common import HORIZON, MODELS, digest, read_json, write_json
from .features import (FEATURES, HORIZON_DELTA, HOUR, HYPOTHETICAL, OUT, PROVENANCE, RAIN,
                       read_archives, scenario_features, utc)

MODEL_ROOT = MODELS / "phase2"
LIMITATION = ("Probability of simulated shallow ponding, conditional on the historical forcing and "
              "hydrological ensemble. Independently verified real-world one-hour forecasting accuracy is unavailable.")
MODEL_PATTERN = re.compile(r"(logistic_regression|random_forest|xgboost)_[ABC]")


class PredictionUnavailable(RuntimeError):
    """A required input or compatible fitted artifact is unavailable."""


@lru_cache(maxsize=12)
def _artifact(path, expected, modified_ns, size):
    if digest(path) != expected:
        raise ValueError("Fitted pipeline checksum mismatch.")
    return joblib.load(path)


def load_manifest(root=MODEL_ROOT):
    active = read_json(root / "active.json")
    run = active["run"]
    if not re.fullmatch("[0-9a-f]{20}", run):
        raise ValueError("Invalid run identifier.")
    path = root / run / "manifest.json"
    if digest(path) != active["manifest_sha256"]:
        raise ValueError("Model manifest checksum mismatch.")
    manifest = read_json(path)
    if manifest["run"] != run:
        raise ValueError("Manifest run does not match the active model pointer.")
    return manifest


def load_model(model=None, root=MODEL_ROOT):
    try:
        manifest = load_manifest(root)
        run = manifest["run"]
        model = model or manifest["selected"]
        if not MODEL_PATTERN.fullmatch(model):
            raise ValueError("Unknown fitted model identifier.")
        metadata = manifest["models"][model]
        config = model[-1]
        algorithm = model[:-2]
        threshold = metadata["threshold"]
        if (metadata["configuration"] != config or metadata["algorithm"] != algorithm
                or metadata["features"] != FEATURES[config] or metadata["label_source"] != PROVENANCE
                or metadata["horizon_minutes"] != HORIZON or not 0 <= threshold <= 1
                or metadata["scikit_learn"] != version("scikit-learn")
                or (algorithm == "xgboost" and metadata["xgboost"] != version("xgboost"))):
            raise ValueError("Model metadata, feature contract or library version is incompatible.")
        path = root / run / (model + ".joblib")
        stat = path.stat()
        bundle = _artifact(path, metadata["artifact_sha256"], stat.st_mtime_ns, stat.st_size)
        if (bundle["model_id"] != model or bundle["run"] != run
                or list(bundle["pipeline"].feature_names_in_) != metadata["features"]
                or list(bundle["pipeline"].classes_) != [False, True]
                or not callable(bundle["pipeline"].predict_proba)):
            raise ValueError("Incompatible fitted pipeline.")
        return bundle, metadata
    except Exception as error:
        raise PredictionUnavailable(f"Phase 2 fitted model unavailable ({type(error).__name__}): {error}") from error


def calibrated_probability(bundle, inputs):
    """Use the fitted classifier and its optional fitted Platt scaling model."""
    raw = np.asarray(bundle["pipeline"].predict_proba(inputs)[:, 1])
    if (not np.isfinite(raw).all()) or (raw < 0).any() or (raw > 1).any():
        raise ValueError("Classifier returned invalid probabilities.")
    calibrator = bundle["calibrator"]
    if calibrator is None:
        return raw
    return calibrator.predict_proba(logit(raw))[:, 1]


def logit(probability):
    probability = np.clip(probability, 1e-6, 1 - 1e-6)
    return np.log(probability / (1 - probability)).reshape(-1, 1)


def predict_batch(inputs, issue, rainfall_source, rain_end, mode, model=None, root=MODEL_ROOT, *, fitted=None):
    issue, rain_end = utc(issue), utc(rain_end)
    if rain_end > issue:
        raise ValueError("Rain observations cannot end after forecast issue.")
    if mode not in ("historical", "scenario", "authorized_live"):
        raise ValueError("Unknown source availability mode.")
    if not inputs.index.is_unique or inputs.index.hasnans:
        raise ValueError("Batch inputs must have unique grid identifiers.")
    bundle, metadata = load_model(model, root) if fitted is None else fitted
    required = metadata["features"]
    output = pd.DataFrame(index=inputs.index.rename("grid_id"))
    output["status"] = inputs.get("eligibility", pd.Series("eligible", index=inputs.index))
    features = inputs.reindex(columns=required).apply(pd.to_numeric, errors="coerce")
    complete = np.isfinite(features).all(axis=1) & features[RAIN[:3]].ge(0).all(axis=1)
    valid = output.status.eq("eligible")
    output.loc[valid & ~complete, "status"] = "missing_or_invalid_features"
    output.loc[valid & complete, "status"] = "available"
    if issue - rain_end >= HOUR:
        output.loc[valid, "status"] = "stale_rainfall"
    output["probability"] = np.nan
    output["predicted_flood"] = pd.Series(pd.NA, index=output.index, dtype="boolean")
    available = output.status.eq("available")
    if available.any():
        try:
            probability = calibrated_probability(bundle, features.loc[available])
            if not np.isfinite(probability).all() or (probability < 0).any() or (probability > 1).any():
                raise ValueError("Invalid calibrated probabilities.")
        except Exception as error:
            raise PredictionUnavailable(f"Fitted model inference failed ({type(error).__name__}): {error}") from error
        output.loc[available, "probability"] = probability
        output.loc[available, "predicted_flood"] = probability >= metadata["threshold"]
    output["issue_utc"] = issue.isoformat()
    output["target_utc"] = (issue + HORIZON_DELTA).isoformat()
    output["horizon_minutes"] = HORIZON
    output["model_id"] = bundle["model_id"]
    output["model_run"] = bundle["run"]
    output["feature_configuration"] = metadata["configuration"]
    output["rainfall_source"] = rainfall_source
    output["rainfall_end_utc"] = rain_end.isoformat()
    output["rainfall_age_minutes"] = (issue - rain_end).total_seconds() / 60
    output["prediction_target_provenance"] = PROVENANCE
    output["mode"] = mode
    return output, metadata


def replay(issue, model=None, source=None, cell_id=None, depths=None, archives=None, geography=None):
    issue = utc(issue)
    cutoff = issue.floor("h")
    try:
        grid = pd.read_parquet(OUT / "geography.parquet").set_index("cell_id") if geography is None else geography
        if cell_id is not None:
            grid = grid.loc[[cell_id]]
        if depths is None:
            archives = read_archives() if archives is None else archives
            if source not in archives:
                raise ValueError("Select an archived IMERG or PERSIANN rainfall product.")
            rain = archives[source].features_at(grid.index, issue)
            mode = "historical"
        else:
            rain = scenario_features(grid.index, issue, depths)
            mode, source = "scenario", HYPOTHETICAL
    except (OSError, ImportError) as error:
        raise PredictionUnavailable(f"Phase 2 prepared inputs unavailable: {error}") from error
    return predict_replay(grid, rain, issue, source, cutoff, mode, model)


def predict_replay(grid, rain, issue, source, cutoff, mode, model=None, *, fitted=None):
    predictions, metadata = predict_batch(grid.join(rain), issue, source, cutoff, mode, model, fitted=fitted)
    missing = predictions.status.eq("missing_or_invalid_features") & rain[RAIN].isna().any(axis=1)
    predictions.loc[missing, "status"] = "missing_archived_rainfall"
    return predictions, metadata


def payload(predictions, metadata):
    info = predictions.iloc[0]
    scored = predictions[predictions.status.eq("available")]
    records = predictions.reset_index().astype(object)
    records = records.where(records.notna(), None).to_dict(orient="records")
    return {
        "status": "research_prediction" if len(scored) else "unavailable",
        "detail": LIMITATION if len(scored) else "No eligible cells have complete rainfall and feature inputs.",
        "mode": info["mode"], "model_version": info.model_run, "selected_model": info.model_id,
        "feature_configuration": info.feature_configuration, "issue_time": info.issue_utc,
        "target_time": info.target_utc, "forecast_horizon_minutes": HORIZON,
        "threshold": metadata["threshold"], "cells_requested": len(predictions), "cells_scored": len(scored),
        "product_id": info.rainfall_source, "data_timestamp": info.rainfall_end_utc,
        "rainfall_age_minutes": info.rainfall_age_minutes, "delivery_status": {
            "scenario": "hypothetical", "historical": "original_delivery_unknown",
            "authorized_live": "verified_by_input_adapter"}[info["mode"]],
        "prediction_target_provenance": PROVENANCE, "calibration": metadata["calibration"],
        "values": scored.probability.to_dict(), "predictions": records,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issue", required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--source")
    modes.add_argument("--depths", nargs=3, type=float)
    parser.add_argument("--model")
    parser.add_argument("--cell-id")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        predictions, metadata = replay(args.issue, args.model, args.source, args.cell_id, args.depths)
    except (KeyError, ValueError, PredictionUnavailable) as error:
        parser.exit(2, f"{error}\n")
    result = payload(predictions, metadata)
    if args.output:
        write_json(args.output, result)
    print(f"{result['status']}: {result['cells_scored']} / {result['cells_requested']} cells; "
          f"{result['selected_model']}; {result['issue_time']} -> {result['target_time']}")
    if result["status"] == "unavailable":
        parser.exit(2, f"{result['detail']}\n")


if __name__ == "__main__":
    main()
