"""Recover an exact one-hour NOAA GFS precipitation forecast by archive byte range."""

import argparse
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

import rasterio
import requests
from rasterio.io import MemoryFile
from rasterio.windows import Window
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .common import RAW, atomic_output, digest, write_json


ARCHIVE = RAW / "weather/gfs_archive"


def field(session, cycle, lead, since):
    address = ("https://noaa-gfs-bdp-pds.s3.amazonaws.com/"
               f"gfs.{cycle:%Y%m%d}/{cycle:%H}/atmos/gfs.t{cycle:%H}z.pgrb2.0p25.f{lead:03d}")
    idx = session.get(address + ".idx", timeout=20)
    idx.raise_for_status()
    lines = idx.text.splitlines()
    target = f":APCP:surface:{since}-{lead} hour acc fcst:"
    matches = [pos for pos, line in enumerate(lines[:-1]) if target in line]
    if len(matches) != 1:
        raise ValueError(f"Archive index has no unique {since}–{lead} hour precipitation field")
    pos = matches[0]
    first, next_field = (int(lines[item].split(":")[1]) for item in (pos, pos + 1))
    byte_range = f"bytes={first}-{next_field - 1}"
    with session.get(address, headers={"Range": byte_range}, stream=True, timeout=(8, 25)) as answer:
        answer.raise_for_status()
        if answer.status_code != 206 or not answer.headers.get("Content-Range", "").startswith(
                f"bytes {first}-{next_field - 1}/"):
            raise ValueError("Archive did not honor the GRIB field byte range")
        body = answer.content
        archived_at = parsedate_to_datetime(answer.headers["Last-Modified"])
    if len(body) != next_field - first or not body.startswith(b"GRIB"):
        raise ValueError("Archive returned an incomplete GRIB field")
    end = cycle + timedelta(hours=lead)
    with MemoryFile(body) as memory, memory.open(driver="GRIB") as field:
        tags = field.tags(1)
        if (not tags.get("GRIB_ELEMENT", "").startswith("APCP")
                or int(tags["GRIB_REF_TIME"].split()[0]) != int(cycle.timestamp())
                or int(tags["GRIB_VALID_TIME"].split()[0]) != int(end.timestamp())
                or tags.get("GRIB_UNIT") != "[kg/(m^2)]"):
            raise ValueError(f"Decoded forecast does not match the requested precipitation window: {tags}")
        row, col = field.index(72.88, 19.08)
        lon, lat = field.xy(row, col)
        value = field.read(1, window=Window(col, row, 1, 1), masked=True)
        if value.size != 1 or value.mask.any() or not 0 <= float(value.item()) < 1000:
            raise ValueError("No usable forecast at the Mumbai grid point")
    path = ARCHIVE / f"{cycle:%Y%m%dT%H}_f{lead:03d}.grib2"
    atomic_output(path, lambda stage: stage.write_bytes(body))
    return {"file": path.name, "source_url": address, "index_url": address + ".idx", "range": byte_range,
             "sha256": digest(path), "initialized_utc": cycle.isoformat(), "archive_last_modified_utc": archived_at.isoformat(),
             "start_utc": (cycle + timedelta(hours=since)).isoformat(), "end_utc": end.isoformat(),
             "latitude": lat, "longitude": lon, "rain_mm": float(value.item())}


def capture(cycle, lead):
    since = (lead - 1) // 6 * 6
    with requests.Session() as session:
        session.mount("https://", HTTPAdapter(max_retries=Retry(
            total=2, backoff_factor=.5, status_forcelist=(429, 500, 502, 503, 504))))
        current = field(session, cycle, lead, since)
        inputs = [current]
        depth = current["rain_mm"]
        if lead - 1 > since:
            prior = field(session, cycle, lead - 1, since)
            inputs.append(prior)
            if (prior["longitude"], prior["latitude"]) != (current["longitude"], current["latitude"]):
                raise ValueError("Accumulations are from different native grid points")
            depth -= prior["rain_mm"]
            if depth < 0:
                raise ValueError("Cumulative precipitation decreases within one accumulation period")
    begin = cycle + timedelta(hours=lead - 1)
    archived_at = max(datetime.fromisoformat(item["archive_last_modified_utc"]) for item in inputs)
    entry = {**current, "start_utc": begin.isoformat(), "archive_last_modified_utc": archived_at.isoformat(),
             "rain_mm": depth, "available_at_window_start_in_archive": cycle <= archived_at <= begin,
             "method": "direct one-hour accumulation" if len(inputs) == 1 else "same-cycle accumulation difference",
             "source_fields": inputs}
    write_json(ARCHIVE / f"{cycle:%Y%m%dT%H}_f{lead:03d}.json", entry)
    print(entry)
    return entry


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cycle", type=lambda value: datetime.strptime(value, "%Y-%m-%dT%H").replace(tzinfo=timezone.utc))
    parser.add_argument("lead", type=int, choices=range(1, 121), metavar="1..120")
    args = parser.parse_args()
    if args.cycle.hour % 6:
        parser.error("The NOAA run starts at 00, 06, 12 or 18 UTC")
    capture(args.cycle, args.lead)
