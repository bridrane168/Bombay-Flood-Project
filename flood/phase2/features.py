"""Shared rainfall-history contract for simulation training and batch inference."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..common import DRAIN_FEATURES, HORIZON, PROCESSED, RAW, TERRAIN_FEATURES

P1 = PROCESSED / "phase1"
OUT = PROCESSED / "phase2"
RAW2 = RAW / "phase2"
HOUR = pd.Timedelta(hours=1)
HORIZON_DELTA = pd.Timedelta(minutes=HORIZON)
IMERG = "NASA_GPM_3IMERGHH_V07_FINAL"
PERSIANN = "UCI_CHRS_PERSIANN_CCS_HOURLY"
HYPOTHETICAL = "user_supplied_hypothetical_rainfall"
LABEL = "simulated_flood_at_t_plus_60min"
PROVENANCE = "simulation_generated_90m_surface_ponding"
RAIN = ["rain_60m_mm", "rain_180m_mm", "rain_peak_3h_mm_per_h", "rain_change_60m_mm"]
TERRAIN = [*TERRAIN_FEATURES, "relative_elevation_m"]
URBAN = [*DRAIN_FEATURES, "worldcover_built_fraction_2021"]
FEATURES = {"A": RAIN, "B": [*RAIN, *TERRAIN], "C": [*RAIN, *TERRAIN, *URBAN]}


def utc(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tzinfo is None:
        raise ValueError("Use an explicit timezone for the forecast issue timestamp.")
    return stamp.tz_convert("UTC")


def feature_frames(hourly_depths):
    """Native hourly depths indexed by UTC interval end, with no future backfill."""
    if hourly_depths.empty:
        return {name: hourly_depths.copy() for name in RAIN}
    if (not hourly_depths.index.is_monotonic_increasing or not hourly_depths.index.is_unique
            or hourly_depths.index.tz is None or not (hourly_depths.index == hourly_depths.index.floor("h")).all()):
        raise ValueError("Rain intervals must have unique, increasing, timezone-aware hourly ends.")
    hourly = hourly_depths.asfreq("h")
    hourly = hourly.where(np.isfinite(hourly) & hourly.ge(0))
    complete = hourly.rolling(3, min_periods=3)
    return dict(zip(RAIN, (hourly, complete.sum(), complete.max(), hourly.diff())))


def hourly_imerg(native):
    wide = native.pivot(index="interval_end_utc", columns="native_index", values="rain_30m_mm").sort_index()
    # Require both half-hours of each UTC hour, including if the whole interval is missing.
    half_hour = wide.asfreq("30min")
    bins = half_hour.resample("h", closed="right", label="right")
    return bins.sum(min_count=2).where(bins.count().eq(2))


@dataclass
class RainArchive:
    source: str
    hourly: pd.DataFrame
    mapping: pd.Series
    native_resolution_deg: float

    def features_at(self, cells, issue):
        history = self.history_at(issue)
        native_features = feature_frames(history)
        native_ids = self.mapping.reindex(cells)
        return pd.DataFrame({name: block.iloc[-1].reindex(native_ids).to_numpy()
                             for name, block in native_features.items()}, index=cells)

    def history_at(self, issue):
        ends = pd.date_range(end=utc(issue).floor("h"), periods=3, freq="h")
        return self.hourly.reindex(ends)


def read_archives():
    """Read materialized, provenance-checked native data prepared offline."""
    return {source: read_archive(source) for source in (IMERG, PERSIANN)}


def archive_files(source):
    key, mapping = {
        IMERG: ("imerg", "rain_cell_mapping"),
        PERSIANN: ("persiann", "persiann_cell_mapping"),
    }[source]
    return OUT / f"{key}_hourly.parquet", P1 / f"{mapping}.parquet"


def read_archive(source):
    hourly, mapping = archive_files(source)
    pixel, resolution = ("native_index", .1) if source == IMERG else ("persiann_pixel_id", .04)
    return RainArchive(source, pd.read_parquet(hourly),
                       pd.read_parquet(mapping).set_index("cell_id")[pixel], resolution)


def scenario_features(cells, issue, hourly_depths):
    """Apply the same features to exactly three hypothetical completed hours."""
    depths = np.asarray(hourly_depths, dtype=float)
    if depths.shape != (3,) or not np.isfinite(depths).all() or (depths < 0).any():
        raise ValueError("Supply three finite, nonnegative hourly depths in mm, oldest first.")
    largest_feature = np.finfo(np.float32).max
    if (depths > largest_feature).any() or depths.sum() > largest_feature:
        raise ValueError("The three-hour rainfall total is too large for the fitted model's numeric input format.")
    ends = pd.date_range(end=utc(issue).floor("h"), periods=3, freq="h")
    frames = feature_frames(pd.DataFrame({"scenario": depths}, index=ends))
    return pd.DataFrame({name: frame.iloc[-1, 0] for name, frame in frames.items()}, index=cells)
