"""Ingest 15-minute station depths into the historical and live forecast inputs."""

import argparse
from contextlib import closing
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlsplit

import geopandas as gpd
import numpy as np
import pandas as pd
import requests

from .common import PROCESSED, RAW, WGS84, atomic_output, digest, read_json, write_json
from .model import ARCHIVE, CURRENT, Unavailable, check_fields, required, utc

GAUGE_COLUMNS = ["station_id", "end_utc", "rain_mm", "product_id"]
RECEIPT_COLUMN = "available_utc"
LIVE_DATABASE = RAW / "rainfall/live_receipts.sqlite"
MAX_BATCH_BYTES = 16 * 1024 * 1024
LIVE_WINDOW = pd.Timedelta(hours=26)


def gauge_rows(frame, product, station_ids, received_at=None):
    fields = GAUGE_COLUMNS if received_at is not None else [*GAUGE_COLUMNS, RECEIPT_COLUMN]
    check_fields(frame, fields, "Station rainfall")
    frame = frame[fields].copy()
    frame.end_utc = utc(frame.end_utc, "Gauge interval end")
    if received_at is None:
        frame[RECEIPT_COLUMN] = utc(frame[RECEIPT_COLUMN], "Recorded receipt")
    else:
        # A live fetch cannot prove availability earlier than the completed receipt.
        frame[RECEIPT_COLUMN] = received_at
    frame.rain_mm = pd.to_numeric(frame.rain_mm, errors="coerce")
    if (not frame.product_id.eq(product).all() or not frame.station_id.isin(station_ids).all()
            or not frame.end_utc.eq(frame.end_utc.dt.floor("15min")).all()
            or frame.end_utc.gt(frame[RECEIPT_COLUMN]).any()
            or not np.isfinite(frame.rain_mm).all() or frame.rain_mm.lt(0).any()
            or frame.duplicated(["station_id", "end_utc"]).any()):
        raise Unavailable("Gauge rows require the configured product and stations, unique 15-minute ends, "
                          "nonnegative depths and receipts at or after the measurement")
    return frame


def mapping_for(grid, stations, max_distance_m):
    check_fields(stations, ["station_id", "lon", "lat"], "Station locations")
    stations = stations.sort_values("station_id", ignore_index=True)
    coordinates = stations[["lon", "lat"]].apply(pd.to_numeric, errors="coerce")
    if (not np.isfinite(max_distance_m) or max_distance_m <= 0
            or stations.station_id.isna().any() or stations.station_id.str.strip().eq("").any()
            or not stations.station_id.is_unique or not coordinates.lon.between(-180, 180).all()
            or not coordinates.lat.between(-90, 90).all()):
        raise Unavailable("Station locations need unique IDs, valid WGS84 coordinates and a positive distance limit")
    points = gpd.GeoSeries(gpd.points_from_xy(coordinates.lon, coordinates.lat), crs=WGS84).to_crs(grid.crs)
    cells, selected = points.sindex.nearest(grid.representative_point(), max_distance=max_distance_m)
    eligible = pd.DataFrame({"cell_id": grid.cell_id.iloc[cells].to_numpy(),
                             "station_id": stations.station_id.iloc[selected].to_numpy()})
    # Tie-break by station ID. Choose a station once, even when its readings go missing.
    mapping = eligible.sort_values("station_id").drop_duplicates("cell_id")
    if mapping.empty:
        raise Unavailable("No station covers a study cell within the configured distance")
    return mapping


def to_cell_rain(observations, mapping, mapping_id):
    halves = observations.assign(bucket=observations.end_utc.dt.ceil("30min"))
    complete = halves.groupby(["station_id", "bucket"], as_index=False).agg(
        end_utc=("end_utc", "max"), available_utc=("available_utc", "max"),
        rain_mm=("rain_mm", "sum"), product_id=("product_id", "first"), count=("end_utc", "size"))
    # Two distinct aligned quarter hours are required. An absent reading never implies zero.
    complete = complete[complete["count"].eq(2)]
    return mapping.merge(complete, on="station_id")[
        ["cell_id", "end_utc", "available_utc", "rain_mm", "product_id"]].assign(mapping_id=mapping_id)


def setup(stations_path, product, max_distance):
    if not product.strip() or "imerg" in product.lower():
        raise Unavailable("Use a distinct, documented station gauge product ID")
    grid_path = required(PROCESSED / "grid.parquet")
    grid_hash = digest(grid_path)
    metadata = read_json(required(PROCESSED / "metadata.json"))
    if grid_hash != metadata["grid"]["sha256"]:
        raise Unavailable("Processed grid changed. Run preprocessing again.")
    stations = pd.read_csv(stations_path, dtype={"station_id": str})
    grid = gpd.read_parquet(grid_path, columns=["cell_id", "geometry"])
    mapping = mapping_for(grid, stations, max_distance)
    receipt = {"product_id": product, "stations_sha256": digest(stations_path), "grid_sha256": grid_hash,
               "max_distance_m": max_distance, "policy": "nearest-station-15m-v1"}
    receipt["mapping_id"] = hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest()
    return mapping, stations.station_id, receipt


def archive(source, mapping, station_ids, receipt):
    original = pd.read_csv(source, dtype={"station_id": str})
    gauges = gauge_rows(original, receipt["product_id"], station_ids)
    out = to_cell_rain(gauges, mapping, receipt["mapping_id"]).assign(grid_sha256=receipt["grid_sha256"])
    if out.empty:
        raise Unavailable("Archive has no complete half-hour gauge intervals assigned to study cells")
    atomic_output(ARCHIVE, lambda path: out.to_parquet(path, index=False))
    write_json(ARCHIVE.with_suffix(".json"), {
        **receipt, "readings_sha256": digest(source), "archive_sha256": digest(ARCHIVE),
        "observed_station_rows": len(gauges), "cell_intervals": len(out),
    })
    return len(out)


def poll(endpoint, file):
    if file is not None:
        with file.open("rb") as stream:
            payload = stream.read(MAX_BATCH_BYTES + 1)
    else:
        url = urlsplit(endpoint)
        if url.scheme != "https" or not url.hostname or url.username is not None or url.fragment:
            raise Unavailable("Provide an authorized HTTPS CSV endpoint without embedded credentials")
        token = os.environ.get("MUMBAI_GAUGE_FEED_TOKEN")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            with requests.get(endpoint, headers=headers, timeout=(10, 30),
                              stream=True, allow_redirects=False) as response:
                if response.status_code != 200:
                    raise Unavailable(f"Gauge endpoint returned HTTP {response.status_code}")
                payload = bytearray()
                for chunk in response.iter_content(65536):
                    payload.extend(chunk)
                    if len(payload) > MAX_BATCH_BYTES:
                        raise Unavailable("Live rainfall batch exceeds 16 MiB")
        except requests.RequestException as error:
            raise Unavailable(f"Gauge endpoint could not be reached ({type(error).__name__})") from None
    received = pd.Timestamp.now(tz="UTC")
    if len(payload) > MAX_BATCH_BYTES:
        raise Unavailable("Live rainfall batch exceeds 16 MiB")
    return pd.read_csv(BytesIO(payload), dtype={"station_id": str}), received


def record_live(gauges, mapping, receipt, received):
    product = receipt["product_id"]
    ignored_revisions = 0
    LIVE_DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(LIVE_DATABASE, timeout=30)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS gauge_receipts (
            product_id TEXT, station_id TEXT, end_utc TEXT, rain_mm REAL, available_utc TEXT,
            PRIMARY KEY (product_id, station_id, end_utc))""")
        db.execute("BEGIN IMMEDIATE")
        for row in gauges.itertuples(index=False):
            key = (product, row.station_id, row.end_utc.isoformat())
            initial = db.execute(
                "SELECT rain_mm FROM gauge_receipts WHERE product_id=? AND station_id=? AND end_utc=?", key
            ).fetchone()
            if initial is not None and initial[0] != row.rain_mm:
                ignored_revisions += 1
                continue
            db.execute("INSERT OR IGNORE INTO gauge_receipts VALUES (?,?,?,?,?)",
                       (*key, row.rain_mm, row.available_utc.isoformat()))
        recent = pd.read_sql_query(
            "SELECT * FROM gauge_receipts WHERE product_id=? AND end_utc>=?",
            db, params=(product, (received - LIVE_WINDOW).floor("15min").isoformat()))
        for column in ("end_utc", RECEIPT_COLUMN):
            recent[column] = pd.to_datetime(recent[column], utc=True, format="mixed")
        out = to_cell_rain(recent, mapping, receipt["mapping_id"]).assign(grid_sha256=receipt["grid_sha256"])
        atomic_output(CURRENT, lambda path: out.to_parquet(path, index=False))
    return len(out), ignored_revisions


def export_receipts(product, output):
    with closing(sqlite3.connect(required(LIVE_DATABASE).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        frame = pd.read_sql_query(
            "SELECT station_id, end_utc, rain_mm, product_id, available_utc FROM gauge_receipts "
            "WHERE product_id=? ORDER BY end_utc, station_id", db, params=(product,))
    if frame.empty:
        raise Unavailable("No live receipts have been recorded for this product")
    atomic_output(output, lambda path: frame.to_csv(path, index=False))
    return len(frame)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", type=Path, help="Station CSV with station_id, lon, lat")
    parser.add_argument("--product", required=True)
    parser.add_argument("--max-distance-m", type=float)
    commands = parser.add_subparsers(dest="mode", required=True)
    historical = commands.add_parser("archive")
    historical.add_argument("source", type=Path)
    live = commands.add_parser("live")
    sources = live.add_mutually_exclusive_group(required=True)
    sources.add_argument("--endpoint")
    sources.add_argument("--file", type=Path)
    live.add_argument("--poll-seconds", type=int, help="Repeat ingestion; omit for a single poll")
    export = commands.add_parser("export-receipts")
    export.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.mode != "export-receipts" and (args.stations is None or args.max_distance_m is None):
        parser.error("archive and live require --stations and --max-distance-m")
    if args.mode == "live" and args.poll_seconds is not None and args.poll_seconds < 1:
        parser.error("--poll-seconds must be positive")
    try:
        if args.mode == "export-receipts":
            print(f"Exported {export_receipts(args.product, args.output)} gauge receipts")
            return
        mapping, station_ids, receipt = setup(args.stations, args.product, args.max_distance_m)
        if args.mode == "archive":
            print(f"Wrote {archive(args.source, mapping, station_ids, receipt)} archived cell intervals")
            return
        while True:
            try:
                rows, received = poll(args.endpoint, args.file)
                gauges = gauge_rows(rows, args.product, station_ids, received)
                count, revised = record_live(gauges, mapping, receipt, received)
                print(f"{received.isoformat()} received {len(gauges)} gauge readings; "
                      f"{count} cell intervals retained; {revised} revisions ignored",
                      flush=True)
            except (Unavailable, OSError, sqlite3.Error, pd.errors.EmptyDataError, pd.errors.ParserError) as error:
                if args.poll_seconds is None:
                    raise
                print(f"Live ingestion failed: {error}", flush=True)
            if args.poll_seconds is None:
                return
            time.sleep(args.poll_seconds)
    except (Unavailable, OSError, sqlite3.Error, pd.errors.EmptyDataError, pd.errors.ParserError) as error:
        parser.exit(1, f"Gauge ingestion unavailable: {error}\n")


if __name__ == "__main__":
    main()
