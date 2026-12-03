"""Build lightweight frontend views from the project's existing research artifacts."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import Resampling
from rasterio.features import shapes
from rasterio.windows import from_bounds
from shapely.geometry import mapping, shape
from sklearn.metrics import average_precision_score, precision_recall_curve

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "web" / "context"
PHASE2 = ROOT / "data" / "processed" / "phase2"


def write(name, data):
    OUTPUT.mkdir(exist_ok=True)
    (OUTPUT / name).write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")


def export_curves():
    report = json.loads((PHASE2 / "evaluation.json").read_text(encoding="utf-8"))
    scores = pd.read_parquet(PHASE2 / "held_out_predictions.parquet")
    target = scores["simulated_flood_at_t_plus_60min"]
    curves = {}
    for model_id, model in report["models"].items():
        values = scores[model_id]
        if len(target) != model["test"]["n"] or not np.isclose(
            average_precision_score(target, values), model["test"]["average_precision"]
        ):
            raise ValueError(f"{model_id} scores do not match the reported evaluation")
        precision, recall, _ = precision_recall_curve(target, values)
        indices = np.unique(np.r_[0, len(recall) - 1, np.searchsorted(-recall, -np.linspace(0, 1, 201))])
        curves[model_id] = [[round(float(recall[i]), 4), round(float(precision[i]), 4)] for i in indices[::-1]]
    write("precision-recall.json", {"run": report["run"], "prevalence": float(target.mean()), "curves": curves})


def round_coordinates(value):
    return round(value, 5) if isinstance(value, float) else [round_coordinates(item) for item in value]


def export_water():
    path = ROOT / "data" / "raw" / "water_history" / "seasonality.tif"
    with rasterio.open(path) as source:
        window = from_bounds(71.95, 18.45, 73.75, 19.75, source.transform).round_offsets().round_lengths()
        height, width = round(window.height / 6), round(window.width / 6)
        values = source.read(1, window=window, out_shape=(height, width), resampling=Resampling.mode)
        transform = source.window_transform(window) * source.transform.scale(window.width / width, window.height / height)
    wet = values == 12
    features = []
    for geometry, _ in shapes(wet.astype("uint8"), mask=wet, transform=transform):
        water = shape(geometry)
        if water.area >= 2e-5:
            simplified = mapping(water.simplify(.00065, preserve_topology=True))
            simplified["coordinates"] = round_coordinates(simplified["coordinates"])
            features.append({"type": "Feature", "properties": {}, "geometry": simplified})
    write("reference-water.json", {"type": "FeatureCollection", "features": features})


if __name__ == "__main__":
    export_curves()
    export_water()
