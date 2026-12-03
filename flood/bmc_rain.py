"""Capture a pilot snapshot from the public BMC disaster-management weather panel."""

import argparse
from contextlib import closing
import logging
from pathlib import Path
import sqlite3
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import requests

from .common import RAW, write_json
from .gauges import GAUGE_COLUMNS, LIVE_DATABASE, RECEIPT_COLUMN, gauge_rows, record_live, setup
from .model import Unavailable

SOURCE = "https://dm.mcgm.gov.in/"
ENDPOINT = "https://dmwebtwo.mcgm.gov.in/api/tabWeatherForecastData/loadById"
PRODUCT = "BMC_DM_AWS_15M"


def reading(station_id, payload, received, source_timezone):
    station = payload.get("locationList") or {}
    observation = payload.get("dummyTestRaingaugeDataDetails") or {}
    if (str(station.get("id")) != station_id or str(observation.get("location")) != station_id
            or str(observation.get("arcInt")) != "15" or "rain" not in observation):
        raise Unavailable(f"Station {station_id} has no matching 15-minute reading")
    timestamp = pd.to_datetime(observation.get("timerecorded"), format="%Y-%m-%d %H:%M:%S.%f",
                               errors="coerce")
    if pd.isna(timestamp):
        raise Unavailable(f"Station {station_id} has no valid dashboard timestamp")
    end = timestamp.tz_localize(source_timezone).tz_convert("UTC")
    return {"station_id": station_id, "product_id": PRODUCT, "end_utc": end.isoformat(),
            "rain_mm": observation["rain"], RECEIPT_COLUMN: received.isoformat()}


def capture(station_ids, source_timezone):
    snapshots, rows = [], []
    with requests.Session() as session:
        session.headers.update({"Origin": SOURCE.rstrip("/"), "Referer": SOURCE})
        for station_id in station_ids:
            if not station_id.isascii() or not station_id.isdecimal():
                raise Unavailable(f"BMC dashboard locations require numeric station IDs: {station_id}")
            try:
                response = session.post(ENDPOINT, json={"id": int(station_id)},
                                        timeout=(8, 15), allow_redirects=False)
                received = pd.Timestamp.now(tz="UTC")
                if response.status_code != 200:
                    raise Unavailable(f"Dashboard returned HTTP {response.status_code}")
                payload = response.json()
                if isinstance(payload, list) and len(payload) == 1:
                    payload = payload[0]
                if not isinstance(payload, dict):
                    raise Unavailable("Unexpected dashboard response format")
                snapshots.append({"station_id": station_id, "received_at_utc": received.isoformat(),
                                  "response": payload})
                row = reading(station_id, payload, received, source_timezone)
                validated = gauge_rows(pd.DataFrame([row]), PRODUCT, [station_id])
                rows.append(validated)
            except (Unavailable, requests.RequestException, ValueError) as error:
                print(f"BMC station {station_id}: {error}")
    return snapshots, rows


def live_summary(now=None):
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    if not LIVE_DATABASE.is_file():
        return {"status": "unavailable", "station_count": 0, "latest_measurement_utc": None, "readings": []}
    try:
        with closing(sqlite3.connect(LIVE_DATABASE.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            records = db.execute("""
                SELECT station_id, end_utc, available_utc, rain_mm FROM (
                    SELECT *, ROW_NUMBER() OVER (PARTITION BY station_id ORDER BY end_utc DESC) AS rank
                    FROM gauge_receipts WHERE product_id=? AND available_utc<=? AND end_utc<=?
                ) WHERE rank=1 ORDER BY station_id
            """, (PRODUCT, now.isoformat(), now.isoformat())).fetchall()
    except sqlite3.Error as error:
        logging.warning("Unable to read the BMC gauge cache: %s", error)
        return {"status": "unavailable", "station_count": 0, "latest_measurement_utc": None, "readings": [],
                "detail": "The local BMC gauge cache is temporarily unavailable."}
    recent = [{"station_id": station, "end_utc": measured, "received_utc": received, "rain_mm": rain}
              for station, measured, received, rain in records
              if now - pd.Timestamp(measured) <= pd.Timedelta(minutes=45)]
    return {"status": "available" if recent else "stale" if records else "unavailable",
            "latest_measurement_utc": max((row[1] for row in records), default=None),
            "station_count": len(recent), "readings": recent}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", type=Path, required=True)
    parser.add_argument("--max-distance-m", type=float, required=True)
    parser.add_argument("--source-timezone", required=True, help="Timezone of the dashboard's unzoned timestamps")
    parser.add_argument("--poll-seconds", type=int, choices=range(300, 86401), metavar="300..86400")
    args = parser.parse_args()
    try:
        tz = ZoneInfo(args.source_timezone)
        mapping, stations, receipt = setup(args.stations, PRODUCT, args.max_distance_m)
        while True:
            snapshots, rows = capture(stations, tz)
            captured = pd.Timestamp.now(tz="UTC")
            if snapshots:
                path = RAW / "rainfall/source" / f"bmc_gauge_pilot_{captured:%Y%m%dT%H%M%S%fZ}.json"
                write_json(path, {"source": SOURCE, "endpoint": ENDPOINT, "source_timezone_assumed": tz.key,
                                  "mode": "public dashboard pilot", "stations": snapshots})
                print(f"Saved dashboard evidence to {path}", flush=True)
            if rows:
                gauges = pd.concat(rows, ignore_index=True)[[*GAUGE_COLUMNS, RECEIPT_COLUMN]]
                count, revised = record_live(gauges, mapping, receipt, captured)
                print(f"Received {len(gauges)} gauge readings; {count} complete mapped half-hours; "
                      f"{revised} revisions ignored", flush=True)
            elif args.poll_seconds is None:
                raise Unavailable("No validated dashboard readings were collected")
            if args.poll_seconds is None:
                return
            time.sleep(args.poll_seconds)
    except (Unavailable, ZoneInfoNotFoundError, OSError) as error:
        parser.exit(1, f"BMC pilot unavailable: {error}\n")


if __name__ == "__main__":
    main()
