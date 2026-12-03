import unittest

import numpy as np
import pandas as pd

from flood.phase1 import (add_event_groups, assert_spatial_split, assert_temporal_groups,
                          eligible_verified_support)
from flood.phase1_observations import classify_proxy
from flood.phase1_rain import persiann_features, retrospective_features
from flood.weather import forecast_hours


class Phase1Tests(unittest.TestCase):
    def test_imerg_windows_keep_gaps_missing_and_observed_zero(self):
        ends = pd.to_datetime(["2025-09-28T00:00Z", "2025-09-28T00:30Z",
                               "2025-09-28T01:30Z", "2025-09-28T02:00Z"], utc=True)
        features = retrospective_features(pd.DataFrame({
            "native_index": [2] * 4, "interval_end_utc": ends, "rain_30m_mm": [0., 1., 2., np.nan],
        }))
        self.assertEqual(features.rain_30m_mm.iloc[0], 0)
        self.assertEqual(features.rain_60m_mm.iloc[1], 1)
        self.assertTrue(features.rain_60m_mm.iloc[2:].isna().all())

    def test_persiann_aggregation_requires_contiguous_hourly_samples(self):
        ends = pd.to_datetime(["2025-08-19T00:00Z", "2025-08-19T01:00Z", "2025-08-19T02:00Z",
                               "2025-08-19T04:00Z", "2025-08-19T05:00Z", "2025-08-19T06:00Z"], utc=True)
        features = persiann_features(pd.DataFrame({
            "persiann_pixel_id": [1] * len(ends), "interval_end_utc": ends,
            "persiann_rain_60m_mm": [0., 1., 2., 0., 0., 0.],
        }))
        self.assertEqual(features.persiann_rain_180m_mm.iloc[2], 3)
        self.assertEqual(features.persiann_peak_3h_mm_per_h.iloc[2], 2)
        self.assertEqual(features.persiann_rain_180m_mm.iloc[-1], 0)
        self.assertTrue(features.persiann_rain_360m_mm.isna().all())

    def test_proxy_leaves_unobserved_and_small_detections_unlabeled(self):
        labels = classify_proxy(pd.DataFrame({
            "eligible_land_pixels": [100] * 4, "reference_known_fraction": [.95] * 4,
            "valid_eligible_land_pixels": [0, 100, 100, 100],
            "eligible_land_observation_coverage": [0, 1, 1, 1],
            "temporary_water_pixels": [0, 0, 4, 5],
            "temporary_water_fraction": [np.nan, 0, .04, .05],
        }))
        self.assertEqual(labels.temporary_water_proxy.fillna(-1).tolist(), [-1, 0, -1, 1])

    def test_point_presence_and_partial_dry_survey_are_ineligible(self):
        evidence = pd.DataFrame({"flooded": [1, 1, 0, 0], "spatial_support_fraction": [0, .01, .99, 1],
                                 "spatial_support": ["point", "flood_extent",
                                                     "surveyed_dry_extent", "surveyed_dry_extent"]})
        self.assertEqual(eligible_verified_support(evidence).tolist(), [False, True, False, True])

    def test_spatial_holdout_rejects_neighbors_across_block_edges(self):
        training = pd.DataFrame({"row": [10], "col": [7], "spatial_block_id": ["left"]})
        testing = pd.DataFrame({"row": [11], "col": [8], "spatial_block_id": ["right"]})
        with self.assertRaisesRegex(ValueError, "buffer"):
            assert_spatial_split(training, testing)
        assert_spatial_split(training, testing.assign(col=9))
        with self.assertRaisesRegex(ValueError, "block"):
            assert_spatial_split(training, testing.assign(col=12, spatial_block_id="left"))

    def test_temporal_guard_rejects_cross_event_antecedent_overlap(self):
        times = pd.to_datetime(["2025-08-18T00:55Z", "2025-08-19T00:05Z", "2025-09-04T01:03Z"])
        grouped = add_event_groups(pd.DataFrame({"target_utc": times}))
        self.assertEqual(grouped.event_id.nunique(), 2)
        grouped["start_utc"] = grouped.target_utc - pd.Timedelta(hours=24)
        assert_temporal_groups(grouped, "event_id", "start_utc", "target_utc")
        with self.assertRaisesRegex(ValueError, "overlap"):
            assert_temporal_groups(grouped.assign(event_id=["a", "b", "c"]), "event_id", "start_utc", "target_utc")

    def test_future_forecast_receipts_are_excluded(self):
        hour = {"start_utc": "2025-08-18T03:00:00Z", "end_utc": "2025-08-18T04:00:00Z", "rain_mm": 2}
        cycle = {"initialized_utc": "2025-08-18T00:00:00Z", "received_utc": "2025-08-18T03:01:00Z",
                 "hourly": [hour]}
        self.assertEqual(list(forecast_hours(cycle)), [])
        self.assertEqual(len(list(forecast_hours(dict(cycle, received_utc="2025-08-18T02:59:00Z")))), 1)
