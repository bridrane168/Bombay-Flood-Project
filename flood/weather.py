"""Capture named GFS cycles with actual local receipt times for prospective replay."""

import argparse
import logging
import math
import time

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .common import RAW, read_json, write_json

ROOT = RAW / "weather"
LATEST = ROOT / "latest.json"
API = "https://single-runs-api.open-meteo.com/v1/forecast"
MODEL = "gfs_global"
PROSPECTIVE_PROFILE = "open-meteo-gfs-global-nearest-mumbai-v1"
GFS_FEATURE = "forecast_rain_60m_mm"
HOUR = pd.Timedelta(hours=1)
MAX_CYCLE_AGE = 12 * HOUR
WEATHER_FIELDS = {"temperature_2m": ("temperature_c", "°C"),
                  "relative_humidity_2m": ("relative_humidity_pct", "%")}


def normalize(payload, initialized, received):
    if (payload.get("utc_offset_seconds") != 0
            or payload.get("hourly_units", {}).get("precipitation") != "mm"
            or initialized > received):
        raise ValueError("Inconsistent forecast units or cycle timestamps")
    hourly = payload["hourly"]
    ends = pd.to_datetime(hourly["time"], utc=True, errors="raise")
    rain = hourly["precipitation"]
    if len(ends) != len(rain) or not ends.is_unique or not ends.is_monotonic_increasing:
        raise ValueError("Inconsistent forecast time series")
    optional = {}
    for name, (field, unit) in WEATHER_FIELDS.items():
        if name in hourly and payload["hourly_units"].get(name) == unit and len(hourly[name]) == len(ends):
            optional[field] = hourly[name]
    rows = []
    for i, (end, value) in enumerate(zip(ends, rain)):
        start = end - HOUR
        if start >= initialized and end == end.floor("h") and finite(value) and value >= 0:
            rows.append({"start_utc": start.isoformat(), "end_utc": end.isoformat(), "rain_mm": float(value),
                         **{field: float(values[i]) for field, values in optional.items() if finite(values[i])}})
    if not rows:
        raise ValueError("Cycle has no valid one-hour rainfall amounts")
    return rows


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def forecast_hours(snapshot):
    """Yield valid provider hours with cycle and availability for exact-time joins."""
    initialized = pd.Timestamp(snapshot["initialized_utc"])
    received = pd.Timestamp(snapshot["received_utc"])
    if initialized.tzinfo is None or received.tzinfo is None or not initialized <= received:
        raise ValueError("Weather snapshot has invalid cycle or receipt timestamps")
    for row in snapshot["hourly"]:
        start, end = (pd.Timestamp(row[key]) for key in ("start_utc", "end_utc"))
        if (start.tzinfo is not None and end.tzinfo is not None and end - start == HOUR
                and start == start.floor("h") and initialized <= received <= start
                and start - initialized <= MAX_CYCLE_AGE and finite(row.get("rain_mm")) and row["rain_mm"] >= 0):
            yield initialized, received, start, end, row


def collect():
    now = pd.Timestamp.now(tz="UTC")
    with requests.Session() as session:
        session.mount("https://", HTTPAdapter(max_retries=Retry(
            total=2, backoff_factor=.5, status_forcelist=(429, 500, 502, 503, 504))))
        for initialized in (now.floor("6h") - pd.Timedelta(hours=6 * i) for i in range(3)):
            params = dict(latitude=19.08, longitude=72.88, models=MODEL,
                          hourly=",".join(["precipitation", *WEATHER_FIELDS]), cell_selection="nearest",
                          timezone="GMT", run=initialized.strftime("%Y-%m-%dT%H:%M"))
            response = session.get(API, params=params, timeout=(8, 25))
            if response.status_code == 400 and "run is not available" in response.text:
                continue
            response.raise_for_status()
            received = pd.Timestamp.now(tz="UTC")
            payload = response.json()
            rows = normalize(payload, initialized, received)
            snapshot = dict(source="NOAA GFS via Open-Meteo Single Runs", model=MODEL, source_url=response.url,
                            profile=PROSPECTIVE_PROFILE,
                            initialized_utc=initialized.isoformat(), received_utc=received.isoformat(),
                            latitude=payload["latitude"], longitude=payload["longitude"], hourly=rows)
            name = received.strftime("%Y%m%dT%H%M%S%fZ") + ".json"
            write_json(ROOT / "snapshots" / name, {**snapshot, "provider_response": payload})
            write_json(LATEST, snapshot)
            return snapshot
    raise ValueError("No recent named GFS cycle is available")


def issue_time_hours(snapshots, expected_point=None):
    hours = {}
    point = expected_point
    for snapshot in snapshots:
        if snapshot.get("profile") != PROSPECTIVE_PROFILE or snapshot.get("model") != MODEL:
            continue
        coordinates = (snapshot["longitude"], snapshot["latitude"])
        if not all(finite(value) for value in coordinates) or (point is not None and point != coordinates):
            raise ValueError("The GFS archive and serving inputs must share one forecast grid point")
        point = coordinates
        for initialized, received, start, _, row in forecast_hours(snapshot):
            rank = (initialized, -received.value)
            if start not in hours or rank > hours[start][0]:
                hours[start] = rank, row["rain_mm"]
    return {start: item[1] for start, item in hours.items()}, point


def conditions(now=None):
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    if not LATEST.is_file():
        return {"status": "unavailable", "detail": "No GFS cycle has been captured."}
    try:
        snapshot = read_json(LATEST)
        initialized = pd.Timestamp(snapshot["initialized_utc"])
        received = pd.Timestamp(snapshot["received_utc"])
        metadata = {key: value for key, value in snapshot.items() if key != "hourly"}
        if not initialized <= received <= now or now - initialized > MAX_CYCLE_AGE:
            return {**metadata, "status": "stale", "detail": "No GFS cycle within the last 12 hours."}
        for _, _, start, _, row in forecast_hours(snapshot):
            if start == now.ceil("h"):
                return {**metadata, "status": "available", "next_full_hour": row}
    except (OSError, ValueError, TypeError, KeyError):
        return {"status": "unavailable", "detail": "The stored GFS snapshot could not be validated."}
    return {**metadata, "status": "unavailable", "detail": "No complete provider hour starts next."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--poll-seconds", type=int, choices=range(60, 86401), metavar="60..86400")
    args = parser.parse_args()
    while True:
        try:
            snapshot = collect()
            print(f"Captured {snapshot['initialized_utc']} cycle at {snapshot['received_utc']}", flush=True)
        except (ValueError, KeyError, requests.RequestException) as error:
            logging.error("Weather capture failed: %s", error)
            if args.poll_seconds is None:
                raise SystemExit(1) from error
        if args.poll_seconds is None:
            return
        time.sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
