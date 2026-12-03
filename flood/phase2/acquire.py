"""Acquire bounded rainfall extensions without modifying the Phase 1 cache."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO

import pandas as pd
import requests

from ..common import PROCESSED, RAW, atomic_output, digest, write_json
from ..phase1_acquire import acquire_persiann_hour, verified_cache

RAW2 = RAW / "phase2"
P1 = PROCESSED / "phase1"
MIRROR = "https://erddap.aoml.noaa.gov/hdb/erddap/griddap/precipitation_{year}_v07.csv"
# Calendar samples include documented July 2024 rains and quieter comparison windows.
STARTS = ("2024-06-09", "2024-07-06", "2024-07-18", "2024-07-24", "2024-08-04",
          "2024-08-23", "2024-09-24", "2025-05-25", "2025-06-15", "2025-07-20")


def imerg_window(date):
    start = pd.Timestamp(date, tz="UTC")
    end = start + pd.Timedelta(days=2)
    last = end - pd.Timedelta(minutes=30)
    path = RAW2 / "imerg" / f"{date}.csv"
    if verified_cache(path):
        return path.name
    query = f"precipitation[({start:%Y-%m-%dT%H:%M:%SZ}):({last:%Y-%m-%dT%H:%M:%SZ})][(18.85):(19.25)][(72.75):(72.95)]"
    answer = requests.get(f"{MIRROR.format(year=start.year)}?{query}", timeout=(10, 65))
    answer.raise_for_status()
    frame = pd.read_csv(BytesIO(answer.content), skiprows=[1])
    keys = frame[["time", "latitude", "longitude"]]
    times = pd.DatetimeIndex(pd.to_datetime(frame.time, utc=True).unique()).sort_values()
    if (len(frame) != 96 * 15 or keys.duplicated().any()
            or not times.equals(pd.date_range(start, end, freq="30min", inclusive="left"))):
        raise ValueError(f"Unexpected NOAA native grid or timeline for {date}")
    atomic_output(path, lambda target: target.write_bytes(answer.content))
    write_json(path.with_suffix(".source.json"), {
        "url": answer.url, "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "sha256": digest(path), "bytes": path.stat().st_size, "native_grid_deg": 0.1,
        "units": "mm/h", "cadence_minutes": 30, "published_utc": None,
        "interval_start_utc": start.isoformat(), "interval_end_exclusive_utc": end.isoformat(),
        "product": "NASA GPM IMERG Final V07, NOAA AOML ERDDAP mirror",
        "zero_note": "Mirror marks its fill value as 0; decoded missing values are preserved.",
    })
    return path.name


def main():
    overpasses = pd.read_parquet(P1 / "dataset_b_retrospective.parquet", columns=["target_utc"])
    hours = sorted(overpasses.target_utc.dt.floor("h").unique())
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs = {pool.submit(imerg_window, date): date for date in STARTS}
        jobs.update({pool.submit(acquire_persiann_hour, hour, RAW2 / "persiann"): str(hour) for hour in hours})
        results = {}
        for job, key in jobs.items():
            try:
                results[key] = {"status": "cached", "file": job.result()}
            except (requests.RequestException, OSError, ValueError) as error:
                results[key] = {"status": "unavailable", "detail": str(error)}
            print(key, results[key], flush=True)
    write_json(RAW2 / "rainfall_acquisition.json", results)


if __name__ == "__main__":
    main()
