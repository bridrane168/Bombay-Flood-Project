"""Independent retrospective benchmark for NASA-mapped surface water in Mumbai."""

import math
import re

import geopandas as gpd
import joblib
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from sklearn import __version__ as sklearn_version
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier
from threadpoolctl import threadpool_limits

from .common import MODELS, PROCESSED, RAW, REPORTS, TERRAIN_FEATURES, atomic_output, digest, read_json, write_json
from .evaluation import best_f1_threshold, evaluate_scores, metrics

SOURCES = RAW / "opera_dswx_s1/catalog.json"
SERIES = PROCESSED / "satellite_water.parquet"
SCORES = PROCESSED / "satellite_water_held_out.parquet"
REPORT = REPORTS / "satellite_water.json"
MODEL = MODELS / "satellite_water.joblib"
MASK = RAW / "water_history/seasonality.tif"
TEMPORARY_SERIES = PROCESSED / "satellite_water_masked.parquet"
WATER_REFERENCE = PROCESSED / "water_seasonality.parquet"
MASKED_MODEL = MODELS / "satellite_water_masked.joblib"
PIXELED_AT_M = 30
MIN_COVERAGE = .6
MIN_PIXELS = 20
WATER_FRACTION = .05
FEATURES = [*TERRAIN_FEATURES, "last_water_fraction", "historical_water_frequency", "days_since_prior_pass"]
FILENAME = re.compile(
    r"OPERA_L3_DSWx-S1_T\w{5}_(\d{8}T\d{6}Z)_(\d{8}T\d{6}Z)_\w+_30_v[\d.]+_B02_BWTR\.tif"
)


def raster_grid(grid):
    xmin, ymin, xmax, ymax = grid.total_bounds
    left = math.floor(xmin / PIXELED_AT_M) * PIXELED_AT_M
    top = math.ceil(ymax / PIXELED_AT_M) * PIXELED_AT_M
    transform = from_origin(left, top, PIXELED_AT_M, PIXELED_AT_M)
    shape = (math.ceil((top - ymin) / PIXELED_AT_M), math.ceil((xmax - left) / PIXELED_AT_M))
    cells = rasterize(((geometry, i) for i, geometry in enumerate(grid.geometry, 1)),
                      out_shape=shape, transform=transform, fill=0, dtype="int32")
    return cells, transform


def source_passes(manifest):
    passes = {}
    for item in manifest["sources"]:
        name = item["file"]
        found = FILENAME.fullmatch(name)
        if found is None:
            raise ValueError(f"Unexpected OPERA BWTR filename: {name}")
        observed, generated = (pd.to_datetime(value, format="%Y%m%dT%H%M%SZ", utc=True)
                               for value in found.groups())
        path = SOURCES.parent / name
        if digest(path) != item["sha256"]:
            raise ValueError(f"OPERA checksum mismatch: {name}")
        if generated < observed:
            raise ValueError(f"OPERA product precedes the sensor observation: {name}")
        published = pd.Timestamp(item["published_utc"]).tz_convert("UTC")
        if published < generated:
            raise ValueError(f"OPERA publication precedes product generation: {name}")
        passes.setdefault(observed, []).append((path, published))
    return passes


def read_seasonality(path, cells, transform, crs):
    if digest(path) != read_json(path.with_suffix(".source.json"))["sha256"]:
        raise ValueError("JRC seasonality checksum mismatch")
    seasonality = np.full(cells.shape, 255, dtype="uint8")
    with rasterio.open(path) as source:
        reproject(rasterio.band(source, 1), seasonality, dst_crs=crs, dst_transform=transform,
                  dst_nodata=255, resampling=Resampling.nearest)
    return seasonality


def summarize(grid, passes, mask_path=None, reference_path=None):
    cells, transform = raster_grid(grid)
    seasonality = None
    if mask_path is not None:
        seasonality = read_seasonality(mask_path, cells, transform, grid.crs)
        spatial_total = np.bincount(cells.ravel(), minlength=len(grid) + 1)[1:]
        known = np.bincount(cells[seasonality <= 12], minlength=len(grid) + 1)[1:]
        if reference_path is not None:
            eligible = (known >= MIN_COVERAGE * spatial_total) & (known >= MIN_PIXELS)
            permanent = np.bincount(cells[seasonality == 12], minlength=len(grid) + 1)[1:]
            seasonal = np.bincount(cells[(seasonality >= 1) & (seasonality <= 11)], minlength=len(grid) + 1)[1:]
            reference = pd.DataFrame({"cell_id": grid.cell_id[eligible],
                                      "permanent": permanent[eligible] / known[eligible],
                                      "seasonal": seasonal[eligible] / known[eligible],
                                      "known_coverage": known[eligible] / spatial_total[eligible]})
            atomic_output(reference_path, lambda path: reference.to_parquet(path, index=False))
        cells[(seasonality >= 12) | (cells == 0)] = 0
    total = np.bincount(cells.ravel(), minlength=len(grid) + 1)[1:]
    outputs = []
    for observed, tiles in sorted(passes.items()):
        land = np.zeros(cells.shape, bool)
        wet = np.zeros(cells.shape, bool)
        for path, _ in tiles:
            with rasterio.open(path) as source:
                data = np.full(cells.shape, 255, dtype="uint8")
                reproject(rasterio.band(source, 1), data, dst_crs=grid.crs, dst_transform=transform,
                          dst_nodata=255, resampling=Resampling.nearest)
            land |= data == 0
            wet |= data == 1
        # Mask official invalid classes and conflicting classifications in tile overlaps.
        classified = (cells != 0) & (land ^ wet)
        valid = np.bincount(cells[classified], minlength=len(grid) + 1)[1:]
        water = np.bincount(cells[classified & wet], minlength=len(grid) + 1)[1:]
        eligible = (valid >= MIN_COVERAGE * total) & (valid >= MIN_PIXELS)
        if seasonality is not None:
            eligible &= known >= MIN_COVERAGE * spatial_total
        available_at = max(published for _, published in tiles)
        outputs.append(pd.DataFrame({"cell_id": grid.cell_id[eligible], "observed_at": observed,
                                     "available_at": available_at, "valid_pixels": valid[eligible],
                                     "coverage": valid[eligible] / total[eligible],
                                     "water_fraction": water[eligible] / valid[eligible]}))
    return pd.concat(outputs, ignore_index=True)


def prepare(series, grid):
    batches = []
    series = series.assign(flooded=series.water_fraction.ge(WATER_FRACTION).astype(int))
    for observed_at, current in series.groupby("observed_at", sort=True):
        history = series[(series.observed_at < observed_at) & (series.available_at <= observed_at)]
        if history.empty:
            continue
        previous = history.sort_values("observed_at").drop_duplicates("cell_id", keep="last")
        previous = previous[["cell_id", "observed_at", "water_fraction"]].rename(columns={
            "observed_at": "prior_observed_at", "water_fraction": "last_water_fraction"})
        frequency = history.groupby("cell_id").flooded.mean().rename("historical_water_frequency")
        rows = current.merge(previous, on="cell_id").join(frequency, on="cell_id")
        rows["days_since_prior_pass"] = (rows.observed_at - rows.prior_observed_at).dt.total_seconds() / 86400
        batches.append(rows)
    if not batches:
        raise ValueError("No overlapping earlier OPERA observations were available")
    rows = pd.concat(batches, ignore_index=True).merge(grid[["cell_id", *TERRAIN_FEATURES]], on="cell_id")
    return rows[np.isfinite(rows[FEATURES]).all(axis=1)].assign(event_id=lambda x: x.observed_at.astype(str))


def compare(series, grid):
    data = prepare(series, grid)
    dates = sorted(data.observed_at.unique())
    if len(dates) < 7:
        raise ValueError("Need at least seven OPERA dates with usable current and earlier observations")
    holdout = max(2, len(dates) // 5)
    train, validation, test = (data[data.observed_at.isin(days)] for days in
                               (dates[:-2 * holdout], dates[-2 * holdout:-holdout], dates[-holdout:]))
    if any(part.flooded.nunique() != 2 for part in (train, validation, test)):
        raise ValueError("Need water and non-water reference cells in each date split")
    if train.available_at.max() > validation.observed_at.min() or validation.available_at.max() > test.observed_at.min():
        raise ValueError("Earlier split labels must be published before the next split begins")
    models = {
        "logistic_regression": make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000)),
        "decision_tree": DecisionTreeClassifier(max_depth=6, min_samples_leaf=20, random_state=42),
        "random_forest": RandomForestClassifier(n_estimators=120, min_samples_leaf=10, n_jobs=2, random_state=42),
        "gradient_boosting": HistGradientBoostingClassifier(early_stopping=False, random_state=42),
    }
    training_metrics, validation_metrics, thresholds, test_metrics = {}, {}, {}, {}
    with threadpool_limits(limits=2):
        for key, model in models.items():
            model.fit(train[FEATURES], train.flooded)
            scores = model.predict_proba(validation[FEATURES])[:, 1]
            thresholds[key] = best_f1_threshold(validation.flooded, scores)
            validation_metrics[key] = metrics(validation.flooded, scores, thresholds[key])
            training_metrics[key] = metrics(train.flooded, model.predict_proba(train[FEATURES])[:, 1], thresholds[key])
        selected = max(models, key=lambda key: validation_metrics[key]["average_precision"])
        winner = models[selected]
        scores = {name: model.predict_proba(test[FEATURES])[:, 1] for name, model in models.items()}
        importance = permutation_importance(winner, validation[FEATURES], validation.flooded,
                                            scoring="average_precision", n_repeats=3, random_state=42)
    threshold = thresholds[selected]
    model_report, scored = evaluate_scores(test, scores[selected], threshold)
    model_report["overpass_metrics"] = model_report.pop("event_metrics")
    model_report.pop("average_precision_event_bootstrap_95")  # Two dates cannot support a stable interval.
    prior = test.last_water_fraction.ge(WATER_FRACTION).astype(float)
    test_metrics.update({name: metrics(test.flooded, score, thresholds[name]) for name, score in scores.items()})
    test_metrics.update({selected: model_report, "persistence": metrics(test.flooded, prior, .5),
                         "prior_water_fraction": metrics(test.flooded, test.last_water_fraction, WATER_FRACTION),
                         "training_prevalence": metrics(test.flooded, np.full(len(test), train.flooded.mean()), .5)})
    earlier_dry = scored.last_water_fraction.lt(WATER_FRACTION)
    new_water = scored.loc[earlier_dry]
    new_water_comparison = ({
        **{name: metrics(new_water.flooded, score[earlier_dry.to_numpy()], thresholds[name])
           for name, score in scores.items()},
        "prior_water_fraction": metrics(new_water.flooded, new_water.last_water_fraction, WATER_FRACTION),
        "persistence": metrics(new_water.flooded, np.zeros(len(new_water)), .5),
    } if len(new_water) else {})
    report = {"selected": selected, "training": training_metrics, "validation": validation_metrics,
              "test": test_metrics, "threshold": threshold,
              "validation_permutation_ap_drop": dict(zip(FEATURES, map(float, importance.importances_mean))),
              "observed_passes": series.observed_at.nunique(), "scikit_learn": sklearn_version,
              "features": FEATURES, "coverage_minimum": MIN_COVERAGE, "valid_pixels_minimum": MIN_PIXELS,
              "splits": {name: {"dates": [value.tz_convert('UTC').isoformat() for value in sorted(part.observed_at.unique())],
                                "rows": len(part), "water_rows": int(part.flooded.sum())}
                         for name, part in (("train", train), ("validation", validation), ("test", test))},
              "new_water_subset": (metrics(new_water.flooded, new_water.score, threshold) if len(new_water) else None),
              "new_water_comparison": new_water_comparison,
              "new_water_positive_rows": int(new_water.flooded.sum()),
              "test_prior_pass_gap_days": {"min": float(test.days_since_prior_pass.min()),
                                            "median": float(test.days_since_prior_pass.median()),
                                            "max": float(test.days_since_prior_pass.max())}}
    return report, scored, winner


def evaluate():
    manifest = read_json(SOURCES)
    grid_path = PROCESSED / "grid.parquet"
    grid = gpd.read_parquet(grid_path)
    passes = source_passes(manifest)
    series = summarize(grid, passes)
    report, scored, winner = compare(series, grid)
    if MASK.is_file():
        masked = summarize(grid, passes, MASK, WATER_REFERENCE)
        experiment, _, masked_model = compare(masked, grid)
        atomic_output(MASKED_MODEL, lambda path: joblib.dump(masked_model, path))
        atomic_output(TEMPORARY_SERIES, lambda path: masked.to_parquet(path, index=False))
        report["masked_experiment"] = dict(experiment, series_sha256=digest(TEMPORARY_SERIES),
                                          target="NASA surface water outside JRC 2024 permanent water",
                                          model_sha256=digest(MASKED_MODEL),
                                          mask_sha256=digest(MASK), reference_sha256=digest(WATER_REFERENCE))
    atomic_output(MODEL, lambda path: joblib.dump(winner, path))
    atomic_output(SERIES, lambda path: series.to_parquet(path, index=False))
    atomic_output(SCORES, lambda path: scored.to_parquet(path, index=False))
    report.update(status="satellite_water_benchmark", target="at least 5% of observed pixels classified as surface water",
                  scope="Retrospective OPERA surface-water benchmark in Mumbai. The reference includes permanent water.",
                  source_acquisitions=len(passes), n_sources=len(manifest["sources"]),
                  grid_sha256=digest(grid_path), model_sha256=digest(MODEL), series_sha256=digest(SERIES),
                  scores_sha256=digest(SCORES), source_manifest_sha256=digest(SOURCES))
    write_json(REPORT, report)
    print(f"Selected {report['selected']} on validation. {report['splits']['test']['rows']} test rows.")


if __name__ == "__main__":
    evaluate()
