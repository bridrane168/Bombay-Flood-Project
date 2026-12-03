import ast
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import types
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from flood.api import app
from flood.common import read_json
from flood.phase2 import inference
from flood.phase2.dataset import SIM_LABEL, assert_dataset, assert_satellite_isolation, proxy_partitions
from flood.phase2.features import FEATURES, LABEL, OUT, PERSIANN, PROVENANCE, feature_frames, scenario_features
from flood.phase2.hydrology import CANDIDATES, Balance


class TemporalAndMassTests(unittest.TestCase):
    def test_future_rain_changes_no_issue_time_features_and_gaps_remain_missing(self):
        times = pd.date_range("2025-08-18", periods=5, freq="h", tz="UTC")
        rainfall = pd.DataFrame({"pixel": [2., 3., 4., 500., 0.]}, index=times)
        before = feature_frames(rainfall)
        rainfall.loc[times[3]:, "pixel"] = 999
        after = feature_frames(rainfall)
        for key in before:
            self.assertEqual(before[key].loc[times[2], "pixel"], after[key].loc[times[2], "pixel"])
        missing = feature_frames(rainfall.drop(times[1]))
        self.assertTrue(pd.isna(missing["rain_180m_mm"].loc[times[2], "pixel"]))

    def test_balance_moves_water_conservatively_and_stays_nonnegative(self):
        n = 2
        area = np.full(n, 8100.)
        domain = types.SimpleNamespace(n=n, area=area, built=np.array([.7, .4]), capture_fraction=np.array([.5, .2]),
                                       elevation=np.array([1., 0.]), left=np.array([0]), right=np.array([1]),
                                       outlet=np.array([1]), edge_width=np.array([90.]), outlet_width=np.array([90.]),
                                       outlet_stage=np.array([-.5]))
        model = Balance(domain, CANDIDATES["P0"])
        for _ in range(30):
            model.step(np.array([60., 0.]), 120)
        results = model.audit()
        self.assertGreater(model.surface[1], 0.)
        self.assertGreater(results["outlet_m3"], 0.)
        self.assertEqual(results["minimum_storage_m"], 0.)
        self.assertAlmostEqual(results["residual_m3"], 0., places=8)

    def test_inference_imports_no_hydrology_or_offline_training(self):
        tree = ast.parse(Path(inference.__file__).read_text(encoding="utf-8"))
        imports = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertTrue({"hydrology", "dataset", "training", "assessment"}.isdisjoint(imports))


@unittest.skipUnless((inference.MODEL_ROOT / "active.json").is_file(), "Run Phase 2 simulation and training for artifact tests")
class TrainedArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grid = pd.read_parquet(OUT / "geography.parquet").set_index("cell_id")
        cls.cells = cls.grid.loc[cls.grid.eligibility.eq("eligible")].head(32)
        cls.issue = pd.Timestamp("2025-08-18T00:03:11Z")
        cls.rain = scenario_features(cls.cells.index, cls.issue, [2, 8, 31])
        cls.inputs = cls.cells.join(cls.rain)

    def predict(self, inputs, model=None, root=inference.MODEL_ROOT):
        return inference.predict_batch(inputs, self.issue, "user_supplied_hypothetical_rainfall",
                                       self.issue.floor("h"), "scenario", model, root)

    def test_probabilities_are_the_fitted_classifier_and_calibrator_outputs(self):
        predictions, metadata = self.predict(self.inputs)
        model, _ = inference.load_model()
        raw = model["pipeline"].predict_proba(self.inputs[metadata["features"]])[:, 1]
        expected = model["calibrator"].predict_proba(inference.logit(raw))[:, 1]
        np.testing.assert_allclose(predictions.probability.to_numpy(), expected)
        np.testing.assert_array_equal(predictions.predicted_flood.to_numpy(), expected >= metadata["threshold"])
        self.assertEqual(predictions.prediction_target_provenance.unique().tolist(), [PROVENANCE])
        self.assertEqual(predictions.model_id.unique().tolist(), [model["model_id"]])
        self.assertTrue(pd.to_datetime(predictions.target_utc).sub(pd.to_datetime(predictions.issue_utc))
                        .eq(pd.Timedelta(minutes=60)).all())

    def test_selecting_another_artifact_changes_inference_and_rain_changes_model_input(self):
        logistic, _ = self.predict(self.inputs, "logistic_regression_A")
        boosted, _ = self.predict(self.inputs, "xgboost_C")
        self.assertTrue(np.any(np.abs(logistic.probability - boosted.probability) > 1e-9))
        dry_inputs = self.cells.join(scenario_features(self.cells.index, self.issue, [0, 0, 0]))
        dry, _ = self.predict(dry_inputs, "logistic_regression_A")
        self.assertTrue(np.any(np.abs(logistic.probability - dry.probability) > 1e-9))

    def test_failed_load_and_missing_or_stale_inputs_are_unavailable(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(inference.PredictionUnavailable):
                self.predict(self.inputs, root=root)
            active = read_json(inference.MODEL_ROOT / "active.json")
            run = active["run"]
            (root / run).mkdir()
            shutil.copyfile(inference.MODEL_ROOT / "active.json", root / "active.json")
            shutil.copyfile(inference.MODEL_ROOT / run / "manifest.json", root / run / "manifest.json")
            (root / run / "logistic_regression_A.joblib").write_bytes(b"corrupt")
            with self.assertRaisesRegex(inference.PredictionUnavailable, "checksum mismatch"):
                self.predict(self.inputs, "logistic_regression_A", root)
        missing, _ = self.predict(self.inputs.drop(columns=["rain_60m_mm"]))
        self.assertTrue(missing.probability.isna().all())
        self.assertTrue(missing.predicted_flood.isna().all())
        self.assertTrue(missing.status.eq("missing_or_invalid_features").all())
        stale, _ = inference.predict_batch(self.inputs, self.issue, PERSIANN,
                                           self.issue.floor("h") - pd.Timedelta(hours=1), "authorized_live")
        self.assertTrue(stale.status.eq("stale_rainfall").all())
        self.assertTrue(stale.probability.isna().all())

    def test_dataset_future_alignment_and_unseen_parents(self):
        keys = ["cell_id", "scenario_id", "parent_event_id", "parameter_id", "partition", "issue_utc", "target_utc",
                "rain_feature_start_utc", "rain_feature_end_utc", "label_source"]
        data = pd.read_parquet(OUT / SIM_LABEL, columns=[*keys, *FEATURES["C"], LABEL, "simulated_state_at_issue"])
        assert_dataset(data)
        assert_satellite_isolation(data)
        self.assertTrue(data[LABEL].ne(data.simulated_state_at_issue).any())
        self.assertEqual(set(data.partition.unique()), {"fit", "tune", "calibrate", "test"})
        _, passes = proxy_partitions()
        development = data.loc[data.partition.ne("test"), "target_utc"]
        for target in passes.query("partition == 'held_out'").target_utc:
            self.assertTrue(development.sub(target).abs().gt(pd.Timedelta(hours=72)).all())

    def test_flask_historical_scenario_and_unavailable_live(self):
        client = app.test_client()
        self.assertEqual(client.get("/api/predictions").status_code, 503)
        cell = self.cells.index[0]
        for mode, extra in (("historical", {"source": PERSIANN}), ("scenario", {"rain_mm": "2,8,31"})):
            response = client.get("/api/predictions", query_string={
                "mode": mode, "issue": "2025-08-23T00:03:11Z", "cell_id": cell,
                "model": "random_forest_C", **extra})
            self.assertEqual(response.status_code, 200, response.json)
            result = response.json["predictions"][0]
            self.assertEqual(result["model_id"], "random_forest_C")
            self.assertEqual(result["target_utc"], "2025-08-23T01:03:11+00:00")
            self.assertEqual(result["probability"], response.json["values"][cell])
            self.assertEqual(result["prediction_target_provenance"], PROVENANCE)
        missing = client.get("/api/predictions", query_string={
            "mode": "historical", "source": PERSIANN, "issue": "2020-01-01T00:00:00Z", "cell_id": cell})
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(missing.json["predictions"][0]["status"], "missing_archived_rainfall")
        self.assertIsNone(missing.json["predictions"][0]["probability"])
        with patch("flood.phase2.inference.load_model", side_effect=inference.PredictionUnavailable("broken artifact")):
            response = client.get("/api/predictions", query_string={
                "mode": "scenario", "rain_mm": "2,8,31", "issue": self.issue.isoformat(), "cell_id": cell})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("values", response.json)


if __name__ == "__main__":
    unittest.main()
