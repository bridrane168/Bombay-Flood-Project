"""Native rainfall records and gap-aware retrospective feature windows."""

import gzip

import numpy as np
import pandas as pd

from .common import RAIN_FEATURES, ROOT, WINDOWS, digest, read_json
from .phase1_acquire import HALF_HOUR, verified_cache
from .rasters import rain_file
from .weather import MODEL, PROSPECTIVE_PROFILE, forecast_hours

PERSIANN_PRODUCT = "UCI_CHRS_PERSIANN_CCS_HOURLY"
PERSIANN_RAIN = ["persiann_rain_60m_mm", "persiann_rain_180m_mm", "persiann_rain_360m_mm",
                 "persiann_peak_3h_mm_per_h"]


def read_persiann(raw_inputs, grid):
    # UCI files use 0–360 longitude, north-to-south rows, and pixel centers.
    resolution, rows, cols = .04, 3000, 9000
    mapping = pd.DataFrame({"cell_id": grid.cell_id,
                            "persiann_row": np.floor((60 - grid.latitude) / resolution).astype(int),
                            "persiann_col": np.floor(grid.longitude.mod(360) / resolution).astype(int)})
    mapping["persiann_pixel_id"] = mapping.persiann_row * cols + mapping.persiann_col
    pixels = mapping.drop(columns="cell_id").drop_duplicates().sort_values("persiann_pixel_id")
    pixels["native_lon"] = ((pixels.persiann_col + .5) * resolution).round(4)
    pixels["native_lat"] = (60 - (pixels.persiann_row + .5) * resolution).round(4)
    earliest, latest = pixels.persiann_row.min(), pixels.persiann_row.max()
    record_count = int((latest - earliest + 1) * cols)
    collected = []
    for path in sorted((raw_inputs / "persiann").glob("*.bin.gz")):
        if not verified_cache(path):
            raise ValueError(f"Missing PERSIANN receipt: {path}")
        receipt = read_json(path.with_suffix(".source.json"))
        start = pd.Timestamp(receipt["interval_start_utc"]).tz_convert("UTC")
        end = pd.Timestamp(receipt["interval_end_utc"]).tz_convert("UTC")
        if (end - start != pd.Timedelta(hours=1) or start != start.floor("h")
                or path.name != f"rgccs1h{start:%y%j%H}.bin.gz"):
            raise ValueError(f"Unexpected PERSIANN interval: {path}")
        with gzip.open(path, "rb") as stream:
            # Read through EOF to check the gzip checksum and the documented grid length.
            raw = stream.read(rows * cols * 2 + 1)
        if len(raw) != rows * cols * 2:
            raise ValueError(f"Unexpected PERSIANN raster size: {path}")
        strip = np.frombuffer(raw, dtype=">i2", count=record_count, offset=int(earliest * cols * 2))
        raw_values = strip[pixels.persiann_pixel_id - earliest * cols]
        collected.append(pixels.assign(
            interval_start_utc=start, interval_end_utc=end,
            published_utc=pd.NaT, generated_utc=pd.NaT,
            local_received_utc=pd.Timestamp(receipt["retrieved_utc"]).tz_convert("UTC"),
            rain_rate_code=raw_values, persiann_rain_60m_mm=np.where(raw_values >= 0, raw_values * .01, np.nan),
            source_asset=path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path),
            product_id=PERSIANN_PRODUCT, operationally_eligible=False,
        ))
    if not collected:
        raise ValueError("Acquire the UCI PERSIANN-CCS archive before building Dataset B")
    frame = pd.concat(collected, ignore_index=True).sort_values(["persiann_pixel_id", "interval_end_utc"])
    if frame.duplicated(["persiann_pixel_id", "interval_end_utc"]).any():
        raise ValueError("Duplicate PERSIANN hourly native pixel")
    return persiann_features(frame), mapping


def persiann_features(frame):
    groups = []
    for _, series in frame.groupby("persiann_pixel_id", sort=True):
        block = series.copy()
        rain = block.persiann_rain_60m_mm
        ends = block.interval_end_utc
        for hours in (3, 6):
            consecutive = ends.sub(ends.shift(hours - 1)).eq(pd.Timedelta(hours=hours - 1))
            block[f"persiann_rain_{hours * 60}m_mm"] = rain.rolling(hours, min_periods=hours).sum().where(consecutive)
        block["persiann_peak_3h_mm_per_h"] = rain.rolling(3, min_periods=3).max().where(
            block.persiann_rain_180m_mm.notna())
        groups.append(block)
    return pd.concat(groups, ignore_index=True)


def native_rain(processed, raw_inputs, metadata):
    mapping = pd.read_parquet(processed / "rain_cells.parquet")
    native = mapping[["native_index", "native_lon", "native_lat"]].drop_duplicates()
    native = native.assign(native_lon=native.native_lon.round(2).astype("float64"),
                           native_lat=native.native_lat.round(2).astype("float64")).round(2)
    if not native.native_index.is_unique or mapping.cell_id.duplicated().any():
        raise ValueError("Existing rain pixel mapping is not unique")
    rain = pd.read_parquet(processed / "rain.parquet").merge(native, on="native_index", validate="many_to_one")
    rain = rain.rename(columns={"end_utc": "interval_end_utc", "available_utc": "generated_utc"})
    rain["interval_start_utc"] = rain.interval_end_utc - HALF_HOUR
    hdf_names = {name.split(".3IMERG.")[1].split("-E")[0]: name for name in metadata["inputs"]
                 if name.endswith(".HDF5")}
    rain["source_asset"] = rain.interval_start_utc.dt.strftime("%Y%m%d-S%H%M%S").map(hdf_names)
    if rain.source_asset.isna().any() or not rain.generated_utc.ge(rain.interval_end_utc).all():
        raise ValueError("Original HDF5 series needs a source and valid generation time per interval")
    rain["local_received_utc"] = pd.NaT
    rain["source_delivery"] = "NASA GES DISC HDF5"
    extras = sorted(path for path in (raw_inputs.parent / "imerg").glob("*.HDF5")
                    if path.name not in {name.rsplit("/", 1)[-1] for name in hdf_names.values()})
    if extras:
        additional = [read_extra_imerg(path, native, metadata["rainfall"]["version"]) for path in extras]
        rain = pd.concat([rain, *additional], ignore_index=True)

    batches = []
    for path in sorted((raw_inputs / "imerg").glob("*.csv")):
        if not verified_cache(path):
            raise ValueError(f"Missing acquisition receipt for {path.name}")
        receipt = read_json(path.with_suffix(".source.json"))
        sample = pd.read_csv(path, skiprows=[1]).rename(
            columns={"latitude": "native_lat", "longitude": "native_lon", "precipitation": "rate_mm_h"})
        sample[["native_lat", "native_lon"]] = sample[["native_lat", "native_lon"]].round(2)
        sample = sample.merge(native, on=["native_lat", "native_lon"], validate="many_to_one")
        sample["interval_start_utc"] = pd.to_datetime(sample.pop("time"), utc=True)
        sample["interval_end_utc"] = sample.interval_start_utc + HALF_HOUR
        sample["source_asset"] = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)
        sample["local_received_utc"] = pd.Timestamp(receipt["retrieved_utc"]).tz_convert("UTC")
        sample["source_delivery"] = "NOAA AOML ERDDAP subset of NASA GES DISC"
        batches.append(sample)
    keys = ["native_index", "interval_end_utc"]
    overlap_count, overlap_mirror_missing, maximum_difference = 0, 0, None
    if batches:
        mirror = pd.concat(batches, ignore_index=True)
        if mirror.duplicated(keys).any():
            raise ValueError("Overlapping ERDDAP subsets provide duplicate native rain keys")
        overlap = rain.merge(mirror, on=keys, suffixes=("_hdf", "_noaa"))
        overlap_count = len(overlap)
        if overlap_count:
            overlap_mirror_missing = int(overlap.rate_mm_h_noaa.isna().sum())
            pair = overlap.loc[overlap.rate_mm_h_noaa.notna()]
            actual, mirrored = pair.rate_mm_h_hdf, pair.rate_mm_h_noaa
            if not np.allclose(actual, mirrored, atol=.005, rtol=0, equal_nan=True):
                raise ValueError("NOAA mirror and original granules disagree on overlapping native rain rates")
            maximum_difference = float((actual - mirrored).abs().max()) if len(pair) else None
        # Preserve original granule and generation metadata for existing keys.
        mirror = mirror.loc[~pd.MultiIndex.from_frame(mirror[keys]).isin(pd.MultiIndex.from_frame(rain[keys]))]
        rain = pd.concat([rain, mirror], ignore_index=True)
    rain["published_utc"] = pd.Series(pd.NaT, index=rain.index, dtype="datetime64[ns, UTC]")
    for name in ("local_received_utc", "generated_utc"):
        rain[name] = pd.to_datetime(rain[name], utc=True)
    rain["rate_mm_h"] = rain.rate_mm_h.where(np.isfinite(rain.rate_mm_h) & rain.rate_mm_h.ge(0))
    rain["rain_30m_mm"] = rain.rate_mm_h * .5
    rain["product_id"] = "NASA_GPM_3IMERGHH_V07_FINAL"
    rain["operationally_eligible"] = False
    if rain.duplicated(keys).any() or not rain.interval_start_utc.eq(rain.interval_start_utc.dt.floor("30min")).all():
        raise ValueError("Retrospective IMERG needs unique half-hour pixel records")
    return rain.sort_values(keys).reset_index(drop=True), mapping, {
        "overlapping_native_values_verified": overlap_count,
        "mirror_missing_at_original_granule_keys": overlap_mirror_missing,
        "maximum_hdf5_mirror_difference_mm_h": maximum_difference,
    }


def read_extra_imerg(path, native, version):
    info, longitude, latitude, values = rain_file(path)
    if info["version"] != version:
        raise ValueError(f"Additional IMERG granule uses a different version: {path}")
    x = np.abs(longitude[:, None] - native.native_lon.to_numpy()).argmin(axis=0)
    y = np.abs(latitude[:, None] - native.native_lat.to_numpy()).argmin(axis=0)
    if not np.allclose(longitude[x], native.native_lon, atol=1e-5, rtol=0) or not np.allclose(
            latitude[y], native.native_lat, atol=1e-5, rtol=0):
        raise ValueError(f"Additional IMERG granule uses different native pixel coordinates: {path}")
    return native.assign(
        rate_mm_h=values[x, y], interval_start_utc=pd.Timestamp(info["start_utc"]),
        interval_end_utc=pd.Timestamp(info["end_exclusive_utc"]), generated_utc=pd.Timestamp(info["generated_utc"]),
        local_received_utc=pd.NaT, source_delivery="NASA GES DISC HDF5",
        source_asset=path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path),
    )


def retrospective_features(rain):
    outputs = []
    for _, block in rain.groupby("native_index", sort=True):
        block = block.copy()
        amounts = block.rain_30m_mm
        ends = block.interval_end_utc
        for name, count in zip(RAIN_FEATURES, WINDOWS):
            consecutive = ends.sub(ends.shift(count - 1)).eq((count - 1) * HALF_HOUR)
            block[name] = amounts.rolling(count, min_periods=count).sum().where(consecutive)
        block["rain_peak_3h_mm_per_h"] = (2 * amounts.rolling(6, min_periods=6).max()).where(
            block.rain_180m_mm.notna())
        block["rain_change_30m_mm"] = amounts.diff().where(block.rain_60m_mm.notna())
        block["rain_feature_end_utc"] = ends
        block["rain_24h_window_start_utc"] = (ends - 48 * HALF_HOUR).where(block.rain_1440m_mm.notna())
        outputs.append(block)
    return pd.concat(outputs, ignore_index=True)


def archived_forecasts(directory):
    records = []
    for path in sorted(directory.glob("*.json")):
        row = read_json(path)
        fields = row.get("source_fields", [row])
        if any(digest(directory / item["file"]) != item["sha256"] for item in fields):
            raise ValueError(f"NOAA GFS raw data differ from archive receipt: {path}")
        cycle, start, end, archived = [pd.Timestamp(row[key]).tz_convert("UTC") for key in
                                      ("initialized_utc", "start_utc", "end_utc", "archive_last_modified_utc")]
        period = pd.Timedelta(hours=1)
        if not cycle <= start < end or end - start != period or not cycle <= archived:
            raise ValueError(f"Incompatible archived forecast timestamps: {path}")
        if (not np.isfinite(row["rain_mm"]) or row["rain_mm"] < 0
                or any(pd.Timestamp(item["initialized_utc"]) != cycle for item in fields)
                or max(pd.Timestamp(item["archive_last_modified_utc"]) for item in fields) != archived):
            raise ValueError(f"Incompatible archived forecast depth or source fields: {path}")
        records.append({"product_id": "NOAA_GFS_PGRB2_0P25", "cycle_utc": cycle, "valid_start_utc": start,
                        "valid_end_utc": end, "archive_last_modified_utc": archived, "published_utc": pd.NaT,
                        "historical_local_received_utc": pd.NaT, "archive_available_by_valid_start": archived <= start,
                        "native_lon": row["longitude"], "native_lat": row["latitude"], "rain_forecast_mm": row["rain_mm"],
                        "source_url": row["source_url"], "source_receipt": path.name})
    frame = pd.DataFrame(records)
    if not frame.empty and frame.duplicated(["cycle_utc", "valid_start_utc"]).any():
        raise ValueError("Duplicate archived NOAA GFS cycle/validity records")
    return frame


def locally_received_forecasts(directory):
    records = []
    for path in sorted(directory.glob("*.json")):
        snapshot = read_json(path)
        if snapshot.get("profile") != PROSPECTIVE_PROFILE or snapshot.get("model") != MODEL:
            continue
        for cycle, receipt, start, end, hour in forecast_hours(snapshot):
            records.append({"issue_utc": start, "forecast_valid_end_utc": end, "forecast_cycle_utc": cycle,
                            "forecast_local_receipt_utc": receipt, "forecast_rain_60m_mm": hour["rain_mm"],
                            "forecast_native_lon": snapshot["longitude"], "forecast_native_lat": snapshot["latitude"],
                            "forecast_source_asset": path.name})
    if not records:
        return pd.DataFrame()
    frame = pd.DataFrame(records)
    if len(frame[["forecast_native_lon", "forecast_native_lat"]].drop_duplicates()) != 1:
        raise ValueError("Locally captured GFS cycles use inconsistent regional points")
    return frame.sort_values(["issue_utc", "forecast_cycle_utc", "forecast_local_receipt_utc"],
                             ascending=[True, False, True]).drop_duplicates("issue_utc")
