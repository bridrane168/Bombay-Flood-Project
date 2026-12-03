"""Integration checks against the actual Phase 2 artifacts and Flask routes."""

from datetime import datetime, timedelta
import gzip
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point, shape

from flood import application
from flood.api import app
from flood.phase2 import inference
from flood.phase2.features import FEATURES, IMERG, PERSIANN, RAIN, scenario_features


class ApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = app.test_client()
        cls.grid = application.grid(application.grid_version())
        cls.cells = cls.grid.loc[cls.grid.eligibility.eq("eligible")].iloc[500:505]
        cls.issue = "2025-08-23T00:03:11Z"
        cls.depths = (2, 8, 31)
        cls.base = {"mode": "scenario", "issue": cls.issue, "rain_mm": "2,8,31"}

    def test_all_nine_model_ids_use_their_own_fitted_pipeline_and_threshold(self):
        inputs = self.cells.join(scenario_features(self.cells.index, self.issue, self.depths))
        options = self.client.get("/api/predictions/options").json
        self.assertEqual(len(options["model_options"]), 9)
        self.assertEqual(options["selected_model"], "random_forest_C")
        self.assertEqual(set(options["models"]), {f"{model}_{config}" for model in
                         ("logistic_regression", "random_forest", "xgboost") for config in "ABC"})
        signatures = set()
        for model in options["model_options"]:
            with self.subTest(model=model["model_id"]):
                model_id = model["model_id"]
                bundle, metadata = inference.load_model(model_id)
                expected = inference.calibrated_probability(bundle, inputs[FEATURES[model["configuration"]]])
                response = self.client.get("/api/predictions", query_string={**self.base, "model": model_id})
                self.assertEqual(response.status_code, 200)
                result = response.json
                self.assertEqual(result["summary"]["available_cells"], 1798)
                scored = {row["grid_id"]: row for row in result["predictions"]}
                received = []
                for cell, probability in zip(self.cells.index, expected):
                    row = scored[cell]
                    self.assertEqual(row["model_id"], model_id)
                    self.assertEqual(row["algorithm"], model["algorithm"])
                    self.assertEqual(row["feature_configuration"], model["configuration"])
                    self.assertEqual(row["classification_threshold"], metadata["threshold"])
                    self.assertAlmostEqual(row["flood_probability"], probability, places=7)
                    self.assertEqual(row["predicted_flood"], probability >= metadata["threshold"])
                    received.append(round(row["flood_probability"], 8))
                signatures.add(tuple(received))
        self.assertEqual(len(signatures), 9)

    def test_full_grid_geometry_probabilities_timing_and_counts(self):
        grid_response = self.client.get("/api/layers/grid", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(grid_response.headers["Content-Encoding"], "gzip")
        features = json.loads(gzip.decompress(grid_response.data))["features"]
        geometry = {item["id"]: item for item in features}
        source_grid = gpd.read_parquet(application.LEGACY_GRID).to_crs(4326).set_index("cell_id")
        self.assertEqual(len(geometry), 2080)
        self.assertEqual(len(features), len(geometry))
        self.assertEqual(geometry.keys(), set(source_grid.index))
        wards = gpd.read_file(application.WARDS).to_crs(self.grid.crs).sort_values("ward")
        intersections = pd.DataFrame({row.ward: self.grid.intersection(row.geometry).area
                                      for row in wards.itertuples()})
        expected_wards = intersections.idxmax(axis=1).where(intersections.max(axis=1).gt(0))
        response = self.client.get("/api/predictions", query_string=self.base)
        self.assertEqual(response.status_code, 200)
        report = response.json
        self.assertEqual(report["summary"]["eligible_cells"], 1798)
        self.assertEqual(report["summary"]["unavailable_cells"], 282)
        self.assertEqual(report["summary"]["max_probability"], max(report["values"].values()))
        self.assertEqual(set(geometry), {row["grid_id"] for row in report["predictions"]})
        flooded = 0
        for row in report["predictions"]:
            cell = row["grid_id"]
            feature = geometry[cell]
            self.assertEqual(feature["properties"]["cell_id"], cell)
            self.assertEqual(row["geometry_ref"]["feature_id"], cell)
            self.assertEqual(row["ward"], expected_wards[cell] if pd.notna(expected_wards[cell]) else None)
            self.assertEqual(shape(feature["geometry"]), source_grid.geometry.loc[cell])
            self.assertEqual(datetime.fromisoformat(row["target_timestamp"]) -
                             datetime.fromisoformat(row["issue_timestamp"]), timedelta(minutes=60))
            self.assertEqual(row["rainfall_history_mm"], list(self.depths))
            self.assertEqual([row[key] for key in RAIN], [31, 41, 31, 23])
            if row["eligibility"] == "eligible":
                self.assertTrue(shape(feature["geometry"]).covers(Point(row["longitude"], row["latitude"])))
                self.assertEqual(row["prediction_status"], "available")
                self.assertEqual(report["values"][cell], row["flood_probability"])
                self.assertGreaterEqual(row["flood_probability"], 0)
                self.assertLessEqual(row["flood_probability"], 1)
                self.assertEqual(row["risk_level"], application.risk_level(row["flood_probability"]))
                flooded += int(row["predicted_flood"])
            else:
                self.assertIsNone(row["flood_probability"])
                self.assertIsNone(row["predicted_flood"])
                self.assertEqual(row["risk_level"], "unavailable")
        self.assertEqual(flooded, report["summary"]["predicted_flooded_cells"])

    def test_archive_choices_replay_and_cell_rainfall_match_the_native_archives(self):
        options = self.client.get("/api/predictions/options").json
        bundle, metadata = inference.load_model()
        self.assertEqual(set(source["source"] for source in options["rainfall_sources"]), {IMERG, PERSIANN})
        for source in options["rainfall_sources"]:
            with self.subTest(source=source["name"]):
                first = next(row for row in source["issues"] if row["cells_with_rainfall"] == len(self.grid.query("eligibility == 'eligible'")))
                cell = self.cells.index[0]
                response = self.client.get("/api/predictions", query_string={
                    "mode": "historical", "source": source["source"], "issue": first["issue_utc"]})
                self.assertEqual(response.status_code, 200)
                data = response.json
                self.assertEqual(data["rainfall"]["native_resolution_deg"], source["native_resolution_deg"])
                self.assertIsNone(data["rainfall"]["published_utc"])
                rain = application.archive(source["source"]).features_at(pd.Index([cell]), first["issue_utc"])
                self.assertEqual(data["summary"]["available_cells"], 1798)
                row = next(row for row in data["predictions"] if row["grid_id"] == cell)
                np.testing.assert_allclose([row[key] for key in RAIN], rain.loc[cell].to_numpy())
                expected = inference.calibrated_probability(bundle, self.grid.loc[[cell]].join(rain)[metadata["features"]])[0]
                self.assertAlmostEqual(row["flood_probability"], expected, places=7)
                history = self.client.get("/api/rainfall/history", query_string={"source": source["source"], "date": first["date"]})
                self.assertEqual(history.status_code, 200)
                self.assertTrue(history.json["hourly"])

    def test_risk_boundaries_and_missing_inputs(self):
        for value, category in ((0, "low"), (.199, "low"), (.2, "moderate"), (.499, "moderate"), (.5, "high"),
                                (.749, "high"), (.75, "very_high"), (1, "very_high"), (None, "unavailable")):
            self.assertEqual(application.risk_level(value), category)
        cell = self.cells.index[0]
        incomplete = self.grid.copy()
        incomplete.loc[cell, "elevation_m"] = np.nan
        with patch("flood.application.grid", return_value=incomplete):
            response = self.client.get("/api/predictions", query_string={**self.base, "rain_mm": "3,8,31", "cell_id": cell})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["predictions"][0]["prediction_status"], "missing_or_invalid_features")
        self.assertEqual(response.json["values"], {})
        with patch("flood.phase2.inference.load_model", side_effect=inference.PredictionUnavailable("missing artifact")):
            response = self.client.get("/api/predictions", query_string={**self.base, "cell_id": cell})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("values", response.json)
        for override in ({"rain_mm": "0,nan,4"}, {"rain_mm": "0,-2,4"}, {"rain_mm": "0,4"},
                         {"rain_mm": "0,inf,4"}, {"rain_mm": "0,1e308,4"}, {"rain_mm": "x,4,3"},
                         {"model": "unknown_C"}, {"model": ""}, {"issue": "2025-08-23T00:00"},
                         {"issue": "2262-04-11T23:30:00Z"}, {"issue": "1677-09-21T00:30:00Z"},
                         {"issue": "2025-01-01T01:00:00+31:00"}, {"horizon": 30}):
            self.assertEqual(self.client.get("/api/predictions", query_string={**self.base, **override}).status_code, 400)

    def test_custom_scenarios_keep_fitted_probabilities_with_a_range_warning(self):
        bundle, metadata = inference.load_model()
        cell = self.cells.index[0]
        scenarios = {"dry": (0, 0, 0), "light": (1, 2, 1), "moderate": (7, 8, 10), "heavy": (12, 18, 25),
                     "increasing": (2, 8, 31), "decreasing": (31, 8, 2), "sustained": (15, 15, 15),
                     "out of range": (60, 80, 100)}
        for name, depths in scenarios.items():
            with self.subTest(scenario=name):
                query = {**self.base, "cell_id": cell, "rain_mm": ",".join(map(str, depths))}
                response = self.client.get("/api/predictions", query_string=query)
                self.assertEqual(response.status_code, 200)
                features = self.grid.loc[[cell]].join(scenario_features(pd.Index([cell]), self.issue, depths))
                expected = inference.calibrated_probability(bundle, features[metadata["features"]])[0]
                self.assertAlmostEqual(response.json["values"][cell], expected, places=7)
                warnings = response.json["scenario_warnings"]
                if name == "out of range":
                    self.assertIn("Outside the recorded training dataset range", warnings[0])
                else:
                    self.assertFalse(warnings)

    def test_cached_response_encoding_preserves_payload_and_fails_closed_when_model_missing(self):
        query = {**self.base, "model": "logistic_regression_A", "cell_id": self.cells.index[0]}
        plain = self.client.get("/api/predictions", query_string=query)
        for _ in range(2):
            encoded = self.client.get("/api/predictions", query_string=query, headers={"Accept-Encoding": "gzip"})
            self.assertEqual(gzip.decompress(encoded.data), plain.data)
            self.assertIn("Accept-Encoding", encoded.vary)
        identity = self.client.get("/api/predictions", query_string=query, headers={"Accept-Encoding": "gzip;q=0"})
        self.assertNotIn("Content-Encoding", identity.headers)
        self.assertEqual(identity.data, plain.data)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            run = inference.load_manifest()["run"]
            (root / run).mkdir()
            shutil.copyfile(inference.MODEL_ROOT / "active.json", root / "active.json")
            shutil.copyfile(inference.MODEL_ROOT / run / "manifest.json", root / run / "manifest.json")
            actual_loader = inference.load_model
            with patch("flood.phase2.inference.load_model", side_effect=lambda model: actual_loader(model, root)):
                missing = self.client.get("/api/predictions", query_string=query)
                self.assertEqual(missing.status_code, 503)
                self.assertNotIn("predictions", missing.json)
                (root / run / "logistic_regression_A.joblib").write_bytes(b"corrupt artifact")
                corrupt = self.client.get("/api/predictions", query_string=query)
                self.assertEqual(corrupt.status_code, 503)
                self.assertIn("checksum mismatch", corrupt.json["detail"])

    def test_current_uses_provider_freshness_without_a_probability_fallback(self):
        gauges = {"status": "stale", "latest_measurement_utc": "2025-08-22T20:00:00+00:00", "readings": []}
        with (patch("flood.application.live_summary", return_value=gauges),
              patch("flood.application.conditions", return_value={"status": "available", "initialized_utc": self.issue}),
              patch("flood.phase2.inference.load_model", side_effect=AssertionError("Current mode must not invoke a model without compatible rain"))):
            current = self.client.get("/api/rainfall/current").json
            unavailable = self.client.get("/api/predictions?mode=current")
        self.assertEqual(current["status"], "unavailable")
        self.assertEqual(current["providers"][2]["status"], "stale")
        self.assertEqual(current["providers"][3]["status"], "available")
        self.assertEqual(unavailable.status_code, 503)
        self.assertNotIn("predictions", unavailable.json)
        self.assertEqual(self.client.get("/api/predictions/screening").status_code, 404)
        self.assertEqual(self.client.get("/api/weather/screening").status_code, 404)

    def test_history_preserves_unknowns_and_observational_sources(self):
        events = self.client.get("/api/history/events").json
        self.assertEqual(len(events["incidents"]), 14)
        self.assertEqual(len(events["locations"]), 110)
        evidence = self.client.get("/api/history/cells").json["cells"]
        first_cell = events["incidents"][0]["cell_id"]
        self.assertEqual(evidence[first_cell]["incident_count"], sum(event["cell_id"] == first_cell for event in events["incidents"]))
        self.assertTrue(any(row["incident_count"] is None for row in evidence.values()))
        unknown = next(row for row in evidence.values() if row["opera_valid_observations"] == 0)
        self.assertIsNone(unknown["opera_detection_count"])
        self.assertIsNone(unknown["opera_detection_frequency"])
        for product in ("opera", "gfm"):
            best = max((row for row in events["passes"] if row["product"] == product), key=lambda row: row["cells_with_coverage"])
            response = self.client.get(f"/api/history/satellite/{product}", query_string={"pass": best["pass_id"]})
            self.assertEqual(len(response.json["values"]), best["cells_with_coverage"])
            self.assertEqual(response.json["source"], best["source"])

    def test_model_analysis_exposes_saved_metrics_and_importance(self):
        report = self.client.get("/api/performance/phase2").json
        self.assertEqual(report["status"], "simulation_trained_evaluation")
        self.assertEqual(len(report["models"]), 9)
        for model, row in report["models"].items():
            metadata = inference.load_manifest()["models"][model]
            self.assertEqual(row["test"], metadata["test"])
            self.assertEqual(row["internal_importance"], metadata["internal_importance"])
            self.assertEqual(row["features"], FEATURES[row["configuration"]])


if __name__ == "__main__":
    unittest.main()
