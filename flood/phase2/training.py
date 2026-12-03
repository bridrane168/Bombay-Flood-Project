"""Common-sample tuning, probability calibration and evaluation of nine models."""

import hashlib
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, confusion_matrix,
                             precision_recall_curve, roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.utils.class_weight import compute_sample_weight
from xgboost import DMatrix, XGBClassifier

from ..common import HORIZON, atomic_output, digest, read_json, write_json
from .dataset import DATASET_SCHEMA, SIM_LABEL, assert_dataset, parquet, regime
from .features import FEATURES, LABEL, OUT, PROVENANCE
from .hydrology import HELD_OUT
from .inference import MODEL_ROOT, calibrated_probability, logit

SEED = 612
CANDIDATES = {
    "logistic_regression": [{"C": .1}, {"C": 1.}, {"C": 10.}],
    "random_forest": [{"max_depth": 8, "min_samples_leaf": 20}, {"max_depth": 14, "min_samples_leaf": 12}],
    "xgboost": [{"max_depth": 3, "learning_rate": .12}, {"max_depth": 6, "learning_rate": .08}],
}


def metrics(actual, probability, threshold):
    actual = np.asarray(actual, dtype=bool)
    probability = np.asarray(probability, dtype=float)
    forecast = probability >= threshold
    tn, fp, fn, tp = (int(x) for x in confusion_matrix(actual, forecast, labels=[0, 1]).ravel())

    def rate(a, b):
        return a / b if b else None

    recall, specificity = rate(tp, tp + fn), rate(tn, tn + fp)
    both = 0 < actual.sum() < len(actual)
    return {
        "n": len(actual), "positive": tp + fn, "predicted_positive": tp + fp,
        "precision": rate(tp, tp + fp), "recall": recall,
        "f1": rate(2 * tp, 2 * tp + fp + fn),
        "balanced_accuracy": (recall + specificity) / 2 if both else None,
        "average_precision": float(average_precision_score(actual, probability)) if actual.any() else None,
        "roc_auc": float(roc_auc_score(actual, probability)) if both else None,
        "brier": float(brier_score_loss(actual, probability)),
        "confusion_matrix": [[tn, fp], [fn, tp]], "iou": rate(tp, tp + fp + fn),
        "false_positive_rate": rate(fp, fp + tn), "false_negative_rate": rate(fn, fn + tp),
    }


def reliability(actual, scores):
    rows = []
    for lower, upper in zip(np.linspace(0, .9, 10), np.linspace(.1, 1, 10)):
        mask = (scores >= lower) & ((scores < upper) if upper < 1 else (scores <= upper))
        if mask.any():
            rows.append({"bin_lower": float(lower), "bin_upper": float(upper), "n": int(mask.sum()),
                         "mean_probability": float(scores[mask].mean()), "observed_positive_fraction": float(actual[mask].mean())})
    return rows


def select_threshold(actual, probability):
    precision, recall, thresholds = precision_recall_curve(actual, probability)
    denom = precision[:-1] + recall[:-1]
    f1 = np.divide(2 * precision[:-1] * recall[:-1], denom, out=np.zeros_like(denom), where=denom > 0)
    return float(thresholds[np.argmax(f1)])


def build_pipeline(algorithm, params):
    preprocessing = [("imputer", SimpleImputer(strategy="median"))]
    if algorithm == "logistic_regression":
        preprocessing += [("scale", StandardScaler())]
        model = LogisticRegression(max_iter=500, random_state=SEED, **params)
    elif algorithm == "random_forest":
        model = RandomForestClassifier(n_estimators=90, random_state=SEED, n_jobs=4, max_samples=.75, **params)
    else:
        model = XGBClassifier(n_estimators=140, max_bin=128, tree_method="hist", objective="binary:logistic",
                              random_state=SEED, n_jobs=4, subsample=.85, colsample_bytree=.9, **params)
    return Pipeline([*preprocessing, ("model", model)])


def fit(frame, features, algorithm, params):
    train = frame.sample(n=min(len(frame), 125_000), random_state=SEED)
    labels = train[LABEL].astype(int)
    if labels.nunique() != 2:
        raise ValueError("Training partition requires both simulated classes.")
    pipeline = build_pipeline(algorithm, params)
    pipeline.fit(train[features], labels, model__sample_weight=compute_sample_weight("balanced", labels))
    return pipeline


def event_ap(frame, scores):
    reports = []
    for indices in frame.groupby("parent_event_id", sort=False).indices.values():
        actual = frame[LABEL].to_numpy()[indices]
        if actual.any() and (~actual).any():
            reports.append(average_precision_score(actual, scores[indices]))
    if not reports:
        raise ValueError("Validation requires at least one parent event with both classes.")
    return float(np.mean(reports))


def fit_probability(pipeline, calibration, features):
    raw = pipeline.predict_proba(calibration[features])[:, 1]
    if calibration[LABEL].nunique() != 2:
        raise ValueError("Probability calibration requires both classes in its development rows.")
    calibrator = LogisticRegression(C=100, random_state=SEED)
    calibrator.fit(logit(raw), calibration[LABEL])
    return calibrator, calibrator.predict_proba(logit(raw))[:, 1]


def fit_candidate(train, tuning, calibration, test, run, algorithm, config):
    features = FEATURES[config]
    model_id = f"{algorithm}_{config}"
    tuning_report = []
    best = None
    for params in CANDIDATES[algorithm]:
        pipeline = fit(train, features, algorithm, params)
        predictions = pipeline.predict_proba(tuning[features])[:, 1]
        score = event_ap(tuning, predictions)
        tuning_report.append({"params": params, "event_macro_average_precision": score})
        if best is None or score > best[0]:
            best = (score, params, pipeline)
    score, params, pipeline = best
    calibrator, calibration_prob = fit_probability(pipeline, calibration, features)
    threshold = select_threshold(calibration[LABEL], calibration_prob)
    bundle = {"pipeline": pipeline, "calibrator": calibrator, "model_id": model_id, "run": run}
    start = perf_counter()
    probability = calibrated_probability(bundle, test[features])
    elapsed = perf_counter() - start
    model = pipeline.named_steps["model"]
    internal = model.coef_[0] if algorithm == "logistic_regression" else model.feature_importances_
    result = {
        "algorithm": algorithm, "configuration": config, "features": features,
        "label_source": PROVENANCE, "horizon_minutes": HORIZON, "seed": SEED,
        "parameters": {name: ("NaN" if isinstance(value, float) and np.isnan(value) else value)
                       for name, value in model.get_params().items()},
        "selected_hyperparameters": params,
        "scikit_learn": version("scikit-learn"), "xgboost": version("xgboost"),
        "threshold": threshold, "tuning": tuning_report, "selection_event_macro_ap": score,
        "calibration": {"method": "Platt sigmoid on raw log-odds", "partition": "calibrate",
                        "slope": float(calibrator.coef_[0, 0]), "intercept": float(calibrator.intercept_[0]),
                        "threshold_method": "maximum F1 on independent development partition",
                        "rows": len(calibration), "parent_events": calibration.parent_event_id.nunique()},
        "development_calibration_metrics": metrics(calibration[LABEL], calibration_prob, threshold),
        "test": metrics(test[LABEL], probability, threshold),
        "test_uncalibrated_brier": float(brier_score_loss(test[LABEL], pipeline.predict_proba(test[features])[:, 1])),
        "reliability": reliability(test[LABEL].to_numpy(), probability),
        "test_inference_seconds": elapsed,
        "internal_importance_method": "standardized logistic coefficient" if algorithm == "logistic_regression"
        else ("mean decrease in impurity" if algorithm == "random_forest" else "normalized gain"),
        "internal_importance": dict(zip(features, map(float, internal))),
        "test_by_rain_regime": {}, "test_by_parameter": {}, "test_by_parent_event": {}, "test_by_source": {},
    }
    for field, target in (("rain_regime", "test_by_rain_regime"), ("parameter_id", "test_by_parameter"),
                          ("parent_event_id", "test_by_parent_event"), ("scenario_source", "test_by_source")):
        for group, index in test.groupby(field, sort=True).indices.items():
            result[target][group] = metrics(test[LABEL].to_numpy()[index], probability[index], threshold)
    return bundle, result, probability


def spatial_check(data, test, selected, model_report):
    grid = pd.read_parquet(OUT / "geography.parquet").set_index("cell_id")
    # Keep a contiguous 4 km northing stripe and exclude its adjacent grid rows from fitting.
    block_start = (int(grid.row.median()) // 8) * 8
    held_ids = grid.index[grid.row.between(block_start, block_start + 7)]
    buffer_ids = grid.index[grid.row.isin([block_start - 1, block_start + 8])]
    develop = data[~data.cell_id.isin(held_ids.union(buffer_ids))]
    train, calibration = (develop[develop.partition.eq(part)] for part in ("fit", "calibrate"))
    evaluate = test[test.cell_id.isin(held_ids)]
    if evaluate.empty or evaluate[LABEL].nunique() < 2 or min(train[LABEL].nunique(), calibration[LABEL].nunique()) < 2:
        return {"status": "insufficient_class_support", "rows": len(evaluate), "stripe_start": block_start}
    features = model_report["features"]
    pipeline = fit(train, features, model_report["algorithm"], model_report["selected_hyperparameters"])
    calibrator, calibration_prob = fit_probability(pipeline, calibration, features)
    threshold = select_threshold(calibration[LABEL], calibration_prob)
    prediction = calibrated_probability({"pipeline": pipeline, "calibrator": calibrator}, evaluate[features])
    reference = calibrated_probability(selected, evaluate[features])
    return {"status": "evaluated", "stripe_rows_inclusive": [block_start, block_start + 7], "buffer_width_m": 500,
            "method": "Fixed hyperparameters from primary protocol; classifier/calibrator refit outside buffered stripe.",
            "spatial_and_temporal_holdout": metrics(evaluate[LABEL], prediction, threshold),
            "temporal_holdout_same_cells": metrics(evaluate[LABEL], reference, model_report["threshold"])}


def tree_explanations(bundle, sample, features):
    pipeline = bundle["pipeline"]
    booster = pipeline.named_steps["model"].get_booster()
    matrix = DMatrix(pipeline.named_steps["imputer"].transform(sample[features]), nthread=2)
    shap = booster.predict(matrix, pred_contribs=True)
    if not np.allclose(shap.sum(axis=1), booster.predict(matrix, output_margin=True), atol=2e-4):
        raise ValueError("XGBoost contribution sums differ from fitted model margins.")
    return {"method": "XGBoost TreeSHAP, raw classifier log-odds before Platt scaling",
            "sample_rows": len(sample), "mean_absolute_contribution": dict(zip(features, np.abs(shap[:, :-1]).mean(axis=0).tolist())),
            "examples": [{"grid_id": row.cell_id, "issue_utc": row.issue_utc.isoformat(), "bias": float(contrib[-1]),
                          "feature_contributions": dict(zip(features, contrib[:-1].tolist()))}
                         for row, contrib in zip(sample.head(5).itertuples(), shap[:5], strict=True)]}


def train():
    provenance = read_json(OUT / "dataset_provenance.json")
    data_path = OUT / SIM_LABEL
    if provenance["schema"] != DATASET_SCHEMA or digest(data_path) != provenance["sha256"]:
        raise ValueError("Training parquet does not match the dataset provenance.")
    data = pd.read_parquet(data_path)
    assert_dataset(data)
    data["rain_regime"] = regime(data.rain_peak_3h_mm_per_h)
    fit_data, tuning, calibration, test = (data.loc[data.partition.eq(part)].reset_index(drop=True)
                                          for part in ("fit", "tune", "calibrate", "test"))
    if any(part[LABEL].nunique() != 2 for part in (fit_data, tuning, calibration, test)):
        raise ValueError("Fit, tune, calibration and final test must each contain both classes. "
                         f"Inspect dataset_provenance.json: {provenance['by_partition']}")
    recipe = digest(Path(__file__))
    environment = f"{version('scikit-learn')}:{version('xgboost')}"
    run = hashlib.sha256(f"{provenance['sha256']}:{recipe}:{environment}".encode()).hexdigest()[:20]
    directory = MODEL_ROOT / run
    results, bundles = {}, {}
    prediction_frame = test[["cell_id", "scenario_id", "parent_event_id", "parameter_id",
                             "scenario_source", "issue_utc", "target_utc", LABEL]].copy()
    for algorithm in CANDIDATES:
        for config in FEATURES:
            print(f"Fitting {algorithm} {config}", flush=True)
            bundle, result, scores = fit_candidate(fit_data, tuning, calibration, test, run, algorithm, config)
            model_id = bundle["model_id"]
            result["dataset_sha256"] = provenance["sha256"]
            result["dataset_schema"] = DATASET_SCHEMA
            model_path = directory / f"{model_id}.joblib"
            atomic_output(model_path, lambda target: joblib.dump(bundle, target, compress=3))
            result["artifact_sha256"] = digest(model_path)
            results[model_id], bundles[model_id] = result, bundle
            prediction_frame[model_id] = scores
    selected_id = max(results, key=lambda key: (
        results[key]["selection_event_macro_ap"], -results[key]["development_calibration_metrics"]["brier"]))
    selected = bundles[selected_id]
    selected_report = results[selected_id]
    # Use a common deterministic permutation sample from the final holdout for interpretation only.
    permutation_sample = test.sample(n=min(18_000, len(test)), random_state=SEED)
    for key, candidate in bundles.items():
        features = results[key]["features"]
        perm = permutation_importance(candidate["pipeline"], permutation_sample[features],
                                      permutation_sample[LABEL].astype(int), scoring="average_precision",
                                      n_repeats=3, random_state=SEED)
        results[key]["permutation_importance_ap"] = {
            name: {"mean": float(mean), "std": float(std)}
            for name, mean, std in zip(features, perm.importances_mean, perm.importances_std)}
        if key.startswith("xgboost"):
            results[key]["tree_shap"] = tree_explanations(candidate, permutation_sample.head(128), features)
    prevalence = float(fit_data[LABEL].mean())
    baseline_pipeline = fit(fit_data, ["rain_60m_mm"], "logistic_regression", {"C": 1.})
    baseline_cal, base_scores = fit_probability(baseline_pipeline, calibration, ["rain_60m_mm"])
    rain_baseline = calibrated_probability({"pipeline": baseline_pipeline, "calibrator": baseline_cal},
                                           test[["rain_60m_mm"]])
    test_reference = ~test.parameter_id.isin(HELD_OUT)
    selected_predictions = prediction_frame[selected_id]
    report = {
        "run": run, "dataset": provenance, "selected": selected_id, "models": results,
        "selection_method": "Highest macro average precision across tuning parent events with both classes, "
                            "then lowest development calibration Brier. Held-out scores do not select the model.",
        "baselines": {"fit_prevalence": metrics(test[LABEL], np.full(len(test), prevalence), .5),
                      "last_hour_rain_logistic": metrics(test[LABEL], rain_baseline,
                                                        select_threshold(calibration[LABEL], base_scores))},
        "ensemble_generalization": {
            key: metrics(test.loc[mask, LABEL], selected_predictions[mask], selected_report["threshold"])
            for key, mask in (("known_parameters_new_storms", test_reference),
                              ("unseen_parameters_new_storms", ~test_reference))},
        "spatial_generalization": spatial_check(data, test, selected, selected_report),
        "exploratory_data_analysis": {
            "feature_quantiles": data[FEATURES["C"]].quantile([0, .25, .5, .75, .99, 1]).to_dict(),
            "classes_by_source_and_partition": data.groupby(["partition", "scenario_source"], sort=True)
            .agg(rows=(LABEL, "size"), positive=(LABEL, "sum")).reset_index().to_dict(orient="records"),
        },
    }
    manifest = directory / "manifest.json"
    write_json(manifest, {"run": run, "selected": selected_id, "models": results})
    parquet(OUT / "held_out_predictions.parquet", prediction_frame)
    write_json(OUT / "evaluation.json", report)
    write_json(MODEL_ROOT / "active.json", {"run": run, "manifest_sha256": digest(manifest)})
    print(f"Selected {selected_id}, run {run}", flush=True)
