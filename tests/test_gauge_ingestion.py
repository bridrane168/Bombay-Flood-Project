"""Verify station times, missing readings and immutable live receipts."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
from shapely import box
from zoneinfo import ZoneInfo

from flood.bmc_rain import reading
from flood.gauges import export_receipts, gauge_rows, mapping_for, record_live, to_cell_rain
from flood.model import Unavailable, read_rain


class GaugeIngestionTests(unittest.TestCase):
    def setUp(self):
        self.at = pd.Timestamp("2021-07-01T01:00:00Z")
        self.map = pd.DataFrame({"station_id": ["A"], "cell_id": ["cell1"]})
        self.rows = pd.DataFrame({"station_id": ["A", "A"], "product_id": ["test", "test"],
                                  "end_utc": [self.at - pd.Timedelta(minutes=15), self.at],
                                  "rain_mm": [1.5, 2.]})
        self.stations = pd.Series(["A"])
        self.mapping_id = "a" * 64

    def test_no_missing_quarter_hour_or_unknown_receipts(self):
        with self.assertRaisesRegex(Unavailable, "available_utc"):
            gauge_rows(self.rows, "test", self.stations)
        real_receipts = [self.at - pd.Timedelta(minutes=10), self.at + pd.Timedelta(minutes=5)]
        rows = gauge_rows(self.rows.assign(available_utc=real_receipts), "test", self.stations)
        self.assertTrue(to_cell_rain(rows.iloc[:1], self.map, self.mapping_id).empty)
        rain = to_cell_rain(rows, self.map, self.mapping_id)
        self.assertEqual(rain.iloc[0].rain_mm, 3.5)
        self.assertEqual(rain.iloc[0].available_utc, real_receipts[1])

    def test_fixed_nearest_station_respects_distance_limit(self):
        stations = pd.DataFrame({"station_id": ["A"], "lon": [72.85], "lat": [19.1]})
        grid = gpd.GeoDataFrame({"cell_id": ["near", "far"]}, geometry=[
            box(72.849, 19.099, 72.851, 19.101), box(72.949, 19.099, 72.951, 19.101),
        ], crs=4326).to_crs(32643)
        result = mapping_for(grid, stations, 1000)
        self.assertEqual(result.cell_id.tolist(), ["near"])

    def test_live_repoll_preserves_first_receipts_and_rejects_incompatible_mapping(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            with patch("flood.gauges.LIVE_DATABASE", directory / "receipt.sqlite"), patch(
                    "flood.gauges.CURRENT", directory / "current.parquet"):
                first = self.at + pd.Timedelta(minutes=2)
                receipt = {"product_id": "test", "mapping_id": self.mapping_id, "grid_sha256": "c" * 64}
                rows = gauge_rows(self.rows, "test", self.stations, first)
                self.assertEqual(record_live(rows, self.map, receipt, first), (1, 0))
                again = first + pd.Timedelta(minutes=2)
                revisions = gauge_rows(self.rows.assign(rain_mm=[9., 2.]), "test", self.stations, again)
                self.assertEqual(record_live(revisions, self.map, receipt, again), (1, 1))
                baked = read_rain(directory / "current.parquet", "test", self.mapping_id)
                self.assertEqual(baked.iloc[0].available_utc, first)
                self.assertEqual(baked.iloc[0].rain_mm, 3.5)
                with self.assertRaisesRegex(Unavailable, "station mapping"):
                    read_rain(directory / "current.parquet", "test", "b" * 64)
                with self.assertRaisesRegex(Unavailable, "different study grid"):
                    read_rain(directory / "current.parquet", "test", expected_grid="d" * 64)
                export = directory / "observed.csv"
                self.assertEqual(export_receipts("test", export), 2)
                self.assertEqual(pd.read_csv(export).rain_mm.tolist(), [1.5, 2.])

    def test_bmc_dashboard_reading_preserves_measurement_and_receipt_times(self):
        payload = {"locationList": {"id": 44}, "dummyTestRaingaugeDataDetails": {
            "location": 44, "arcInt": "15", "timerecorded": "2026-12-01 03:15:00.0", "rain": "0.00"}}
        received = pd.Timestamp("2026-11-30T21:59:00Z")
        row = reading("44", payload, received, ZoneInfo("Asia/Kolkata"))
        self.assertEqual(row["end_utc"], "2026-11-30T21:45:00+00:00")
        self.assertEqual(row["available_utc"], "2026-11-30T21:59:00+00:00")
        self.assertEqual(row["rain_mm"], "0.00")
        with self.assertRaisesRegex(Unavailable, "no matching"):
            reading("119", payload, received, ZoneInfo("Asia/Kolkata"))
