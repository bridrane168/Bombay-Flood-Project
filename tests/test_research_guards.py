"""Regression checks for as-of features and the forecast gate."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from flood.api import app
from flood.common import PROCESSED
from flood.evaluation import best_f1_threshold, evaluate_scores, onset_report, persistence_scores
from flood.model import Unavailable, partitions, rain_features, utc
from flood.satellite import REPORT as SATELLITE_REPORT
from flood.trial import record


class RainAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.issue = pd.Timestamp("2021-07-01T01:00:00Z")
        self.cells = pd.DataFrame({"cell_id": ["43N_530_4200"], "issue_utc": [self.issue]})
        ends = pd.date_range(end=self.issue - pd.Timedelta(minutes=30), periods=48, freq="30min")
        self.rain = pd.DataFrame({"cell_id": "43N_530_4200", "end_utc": ends,
                                  "available_utc": ends + pd.Timedelta(minutes=15),
                                  "rain_mm": 1.}).set_index(["cell_id", "end_utc"])

    def test_accumulation_uses_available_intervals_only(self):
        feature = rain_features(self.cells, self.rain, 30).iloc[0]
        self.assertEqual(feature.tolist(), [1., 2., 6., 12., 48., 24., 2., 0.])
        self.rain.iloc[-1, self.rain.columns.get_loc("available_utc")] = self.issue + pd.Timedelta(seconds=1)
        self.assertTrue(rain_features(self.cells, self.rain, 30).isna().all().all())

    def test_missing_history_propagates_only_to_affected_window(self):
        feature = rain_features(self.cells, self.rain.iloc[1:], 30).iloc[0]
        self.assertEqual(feature.iloc[:4].tolist(), [1., 2., 6., 12.])
        self.assertTrue(pd.isna(feature["rain_1440m_mm"]))
        self.assertEqual(feature["rain_720m_mm"], 24.)

    def test_timestamps_require_explicit_timezone_and_alignment(self):
        values = utc(pd.Series(["2021-07-01T06:30:00+05:30"]), "test", aligned=True)
        self.assertEqual(values.iloc[0], self.issue)
        for timestamp in ["2021-07-01T01:00:00", "2021-07-01T01:01:00Z"]:
            with self.assertRaises(Unavailable):
                utc(pd.Series([timestamp]), "test", aligned=True)


class SplitTests(unittest.TestCase):
    def test_periods_stay_intact_and_chronological(self):
        events = pd.date_range("2021-06-01", periods=6, freq="72h", tz="UTC")
        frame = pd.DataFrame([{"event_id": f"event-{idx}", "issue_utc": at,
                               "observed_at": at + pd.Timedelta(hours=1), "flooded": flooded}
                              for idx, at in enumerate(events) for flooded in (0, 1)])
        train, validate, test = partitions(frame.sample(frac=1, random_state=42))
        self.assertEqual([len(part) for part in [train, validate, test]], [4, 4, 4])
        self.assertLess(train.observed_at.max(), validate.issue_utc.min())
        self.assertLess(validate.observed_at.max(), test.issue_utc.min())
        frame.loc[frame.event_id == "event-1", "issue_utc"] = events[0] + pd.Timedelta(hours=5)
        with self.assertRaisesRegex(Unavailable, "disjoint"):
            partitions(frame)

    def test_preserves_entire_latest_year_when_coverage_permits(self):
        times = pd.to_datetime(["2021-07-01", "2021-07-05", "2021-07-10", "2021-07-15",
                                "2022-07-01", "2022-07-05", "2022-07-10"], utc=True)
        frame = pd.DataFrame([{"event_id": i, "issue_utc": at,
                               "observed_at": at + pd.Timedelta(hours=1), "flooded": value}
                              for i, at in enumerate(times) for value in (0, 1)])
        train, validation, test = partitions(frame)
        self.assertEqual(set(test.event_id), {4, 5, 6})
        self.assertLess(train.observed_at.max(), validation.issue_utc.min())


class ForecastEvaluationTests(unittest.TestCase):
    def test_persistence_uses_freshest_available_observation_in_same_storm(self):
        at = pd.Timestamp("2021-07-01T01:00:00Z")
        issues = pd.DataFrame({"event_id": ["storm", "other"], "cell_id": ["a", "a"], "issue_utc": at})
        observations = pd.DataFrame({"event_id": ["storm", "storm"], "cell_id": ["a", "a"],
                                     "observed_at": [at, at - pd.Timedelta(minutes=30)],
                                     "available_at": [at + pd.Timedelta(minutes=1), at],
                                     "flooded": [1, 0]})
        scores = persistence_scores(issues, observations)
        self.assertEqual(scores.iloc[0], 0)
        self.assertTrue(pd.isna(scores.iloc[1]))

    def test_onset_counts_missed_and_excludes_gaps(self):
        at = pd.Timestamp("2021-07-01T01:00:00Z")
        half_hour = pd.Timedelta(minutes=30)
        observations = pd.DataFrame([{"event_id": "storm", "cell_id": cell, "observed_at": timestamp,
                                      "flooded": wet}
                                     for cell in ("alert", "miss", "no_status")
                                     for timestamp, wet in
                                     ([(at - half_hour, 0), (at, 0), (at + half_hour, 1)] if cell != "no_status"
                                      else [(at - half_hour, 0), (at + half_hour, 1)])])
        forecasts = pd.DataFrame({"event_id": ["storm", "storm", "storm"], "cell_id": ["alert", "miss", "no_status"],
                                  "issue_utc": at - half_hour, "predicted": [True, False, True]})
        result = onset_report(forecasts, observations)
        self.assertEqual(result["evaluable_transitions"], 2)
        self.assertEqual(result["missed_transitions"], 1)
        self.assertEqual(result["lead_to_first_observed_wet_minutes"], [60])

    def test_binary_baseline_evaluation_preserves_row_order(self):
        frame = pd.DataFrame({"event_id": ["future", "early", "future", "early"],
                              "flooded": [0, 1, 1, 0]})
        rain = pd.Series([0., 2., 4., 1.])
        cutoff = best_f1_threshold(frame.flooded, rain)
        report, scored = evaluate_scores(frame, (rain >= cutoff).astype(float), .5)
        self.assertEqual(cutoff, 2.)
        self.assertEqual(report["false_alerts"], 0)
        self.assertEqual(scored.predicted.tolist(), [False, True, True, False])


class APITests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_research_gate_does_not_fall_back_to_demo(self):
        with patch("flood.api.model_report", side_effect=Unavailable("No evaluated research model")):
            for route in ["/api/predictions?horizon=60", "/api/performance"]:
                response = self.client.get(route)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json["status"], "unavailable")
                self.assertNotIn("values", response.json)

    def test_bad_requests(self):
        for route in ["/api/predictions?horizon=30", "/api/predictions?cell_id=invalid",
                      "/api/rainfall?end=2021-06-23T12:00:00", "/api/history/satellite/opera"]:
            self.assertEqual(self.client.get(route).status_code, 400)

    def test_trial_records_unavailable_attempt(self):
        from flood.common import read_json

        with TemporaryDirectory() as directory, patch("flood.trial.REPORTS", Path(directory)), patch(
                "flood.api.model_report", side_effect=Unavailable("No evaluated research model")):
            path, status = record()
            snapshot = read_json(path)
            self.assertEqual(status, 503)
            self.assertEqual(snapshot["forecast"]["status"], "unavailable")
            self.assertNotIn("values", snapshot["forecast"])

    @unittest.skipUnless((PROCESSED / "grid.parquet").is_file(), "Run preprocessing to verify local layers")
    def test_processed_research_and_retired_demo_routes(self):
        grid = self.client.get("/api/layers/grid").json
        timeline = self.client.get("/api/times").json["rainfall"]
        archive = self.client.get("/api/rainfall", query_string={"end": timeline[-1]}).json
        demo = self.client.get("/api/demo?frame=1")
        self.assertEqual(archive["status"], "retrospective")
        self.assertEqual(archive["native_resolution_deg"], .1)
        self.assertLessEqual(archive["values"].keys(), {row["properties"]["cell_id"] for row in grid["features"]})
        self.assertEqual(demo.status_code, 404)
        self.assertNotIn("values", demo.json)

    @unittest.skipUnless(SATELLITE_REPORT.is_file(), "Run the satellite benchmark to verify its served artifacts")
    def test_satellite_observation_and_held_out_layers(self):
        timeline = self.client.get("/api/times").json
        report = self.client.get("/api/satellite/performance").json
        held_out = timeline["satellite_estimates"]
        self.assertEqual(held_out, report["splits"]["test"]["dates"])
        at = held_out[-1]
        observed = self.client.get("/api/satellite/observed", query_string={"at": at}).json
        estimated = self.client.get("/api/satellite/estimates", query_string={"at": at}).json
        self.assertEqual(observed["status"], "satellite_observation")
        self.assertEqual(estimated["status"], "satellite_held_out_estimate")
        self.assertTrue(estimated["values"])
        self.assertLessEqual(estimated["values"].keys(), observed["values"].keys())
        self.assertTrue(all(pd.Timestamp(prior) < pd.Timestamp(at) for prior in estimated["prior_date"].values()))
        self.assertTrue(all(report["coverage_minimum"] <= value <= 1 for value in observed["coverage"].values()))
        self.assertNotIn("forecast_horizon_minutes", estimated)
        earlier = timeline["satellite_observed"][0]
        self.assertNotIn(earlier, held_out)
        self.assertEqual(self.client.get("/api/satellite/estimates", query_string={"at": earlier}).status_code, 404)
