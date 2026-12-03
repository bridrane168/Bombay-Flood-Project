import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd
import geopandas as gpd
from shapely.geometry import box

from flood.api import app
from flood.common import write_json
from flood.history import HISTORY
from flood.site_replay import join_sites
from flood.weather import MODEL, PROSPECTIVE_PROFILE, conditions, issue_time_hours, normalize


class WeatherTests(unittest.TestCase):
    def test_hourly_depth_excludes_preinitialization_and_missing_values(self):
        cycle = pd.Timestamp("2025-08-18T18:00:00Z")
        source = {"utc_offset_seconds": 0, "hourly_units": {"precipitation": "mm"}, "hourly": {
            "time": ["2025-08-18T18:00", "2025-08-18T19:00", "2025-08-18T20:00"],
            "precipitation": [99, 2, None]}}
        self.assertEqual([row["rain_mm"] for row in normalize(source, cycle, cycle)], [2])

    def test_stale_capture_omits_weather_amount(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "latest.json"
            write_json(path, {"initialized_utc": "2025-08-18T18:00:00Z", "received_utc": "2025-08-18T22:00:00Z",
                              "hourly": [{"start_utc": "2025-08-19T10:00:00Z", "rain_mm": 8.0}]})
            with patch("flood.weather.LATEST", path):
                result = conditions(pd.Timestamp("2025-08-19T10:00:00Z"))
            self.assertEqual(result["status"], "stale")
            self.assertNotIn("next_full_hour", result)

    def test_site_replay_drops_forecast_received_after_issue(self):
        raw = pd.DataFrame([dict(site_id="sample", event_id="test", lon=72.88, lat=19.08,
                                 observed_at="2025-08-19T02:00:00Z", received_at="2025-08-19T02:02:00Z",
                                 status="dry", confidence="high", source="test fixture")])
        snapshot = dict(initialized_utc="2025-08-18T18:00:00Z", received_utc="2025-08-19T01:01:00Z",
                        longitude=72.88, latitude=19.08, hourly=[dict(start_utc="2025-08-19T01:00:00Z",
                                                                    end_utc="2025-08-19T02:00:00Z", rain_mm=3)])
        result = join_sites(raw, [snapshot]).iloc[0]
        self.assertTrue(pd.isna(result.context_gfs_rain_mm))
        self.assertEqual(result.flooded_at_site, 0)
        self.assertNotIn("cell_id", result.index)
        result = join_sites(raw, [dict(snapshot, received_utc="2025-08-19T00:59:00Z")]).iloc[0]
        self.assertEqual(result.context_gfs_rain_mm, 3)

    def test_only_profile_and_exact_received_hour_enter_predictors(self):
        start = pd.Timestamp("2025-08-19T01:00:00Z")
        sample = dict(model=MODEL, profile=PROSPECTIVE_PROFILE,
                      initialized_utc="2025-08-18T18:00:00Z", received_utc="2025-08-18T22:00:00Z",
                      longitude=73.0, latitude=19.0, hourly=[{"start_utc": start.isoformat(),
                                                               "end_utc": "2025-08-19T02:00:00Z", "rain_mm": 2.5}])
        late = dict(sample, received_utc="2025-08-19T01:00:01Z")
        hours, point = issue_time_hours([late, dict(sample, profile="other"), sample])
        self.assertEqual(hours, {start: 2.5})
        self.assertEqual(point, (73.0, 19.0))
        with self.assertRaisesRegex(ValueError, "share one forecast grid point"):
            issue_time_hours([sample, dict(sample, latitude=19.25)])

    def test_uncertain_site_stays_site_level_when_mapping_is_ambiguous(self):
        grid = gpd.GeoDataFrame({"cell_id": ["a"], "elevation_m": [5], "slope_deg": [1], "relief_m": [3],
                                 "drain_density_km_km2": [2]}, geometry=[box(72.87, 19.07, 72.89, 19.09)], crs=4326)
        check = dict(site_id="sample", event_id="test", lon=72.88, lat=19.08, source="test fixture",
                     observed_at="2025-08-19T02:00:00Z", received_at="2025-08-19T02:02:00Z", status="dry", confidence="high")
        records = pd.DataFrame([dict(check, positional_uncertainty_m=10),
                                dict(check, site_id="uncertain", positional_uncertainty_m=1500)])
        result = join_sites(records, [], grid)
        self.assertEqual(result.context_cell_id.iloc[0], "a")
        self.assertTrue(pd.isna(result.context_cell_id.iloc[1]))
        self.assertEqual(result.flooded_at_site.tolist(), [0, 0])
        self.assertNotIn("flooded", result)


class ExpansionAPITests(unittest.TestCase):
    @unittest.skipUnless(HISTORY.is_file(), "Build the historical mapping first")
    def test_historical_reports_expose_date_precision_and_context(self):
        result = app.test_client().get("/api/observations")
        self.assertEqual(result.status_code, 200)
        payload = result.json
        self.assertTrue(payload["locations"] and payload["occurrences"])
        self.assertTrue(all(row["precision"] == "date" for row in payload["occurrences"]))
        self.assertTrue(any("imerg_context" in row for row in payload["occurrences"]))
        self.assertTrue(all(isinstance(value, int) for value in payload["susceptibility"]["values"].values()))

    def test_weather_and_forecast_readiness_are_separate(self):
        client = app.test_client()
        weather = client.get("/api/weather")
        self.assertEqual(weather.status_code, 200)
        self.assertIn("readings", weather.json["gauges"])
        self.assertIn("observations", client.get("/api/predictions/readiness").json)

    def test_invalid_gauge_cache_does_not_hide_rainfall_outlook(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.sqlite"
            path.write_text("unreadable database", encoding="utf-8")
            with patch("flood.bmc_rain.LIVE_DATABASE", path), patch(
                    "flood.api.conditions", return_value={"status": "available"}), self.assertLogs(level="WARNING"):
                result = app.test_client().get("/api/weather")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json["status"], "available")
            self.assertEqual(result.json["gauges"]["status"], "unavailable")

