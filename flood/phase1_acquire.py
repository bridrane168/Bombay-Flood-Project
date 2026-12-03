"""Acquire bounded public inputs for the Phase 1 research tables."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
import re
from shutil import copyfile

import pandas as pd
import rasterio
import requests
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds

from .common import BBOX, RAW, atomic_output, digest, read_json, write_json
from .satellite import FILENAME, SERIES, SOURCES

INPUTS = RAW / "phase1"
IMERG_URL = "https://erddap.aoml.noaa.gov/hdb/erddap/griddap/precipitation_2025_v07.csv"
CMR = "https://cmr.earthdata.nasa.gov/search/granules.umm_json"
WORLDCOVER = ("https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
              "ESA_WorldCover_10m_2021_v200_N18E072_Map.tif")
HALF_HOUR = pd.Timedelta(minutes=30)
PERSIANN = "https://persiann.eng.uci.edu/CHRSdata/PERSIANN-CCS/hrly/"
PERSIANN_HOURS = 6
GFM_STAC = "https://catalogue.services.eodc.eu/search"
GFM_WINDOWS = (
    "2024-07-07T18:00:00Z/2024-07-08T18:00:00Z",
    "2024-07-19T18:00:00Z/2024-07-20T18:30:00Z",
    "2025-08-14T18:30:00Z/2025-08-20T18:30:00Z",
    "2025-09-27T21:00:00Z/2025-09-28T02:00:00Z",
)
GFM_LAYERS = ("ensemble_flood_extent", "exclusion_mask", "reference_water_mask", "ensemble_likelihood", "advisory_flags")


def pass_windows(catalog):
    anchors = {pd.to_datetime(FILENAME.fullmatch(item["file"])[1], format="%Y%m%dT%H%M%SZ", utc=True)
               .floor("30min") for item in catalog["sources"]}
    # Cache one complete antecedent day per acquisition, including an excluded
    # acquisition's context for diagnosing whether rainfall or coverage failed.
    windows = [(anchor - pd.Timedelta(hours=24), anchor) for anchor in anchors]
    # Fill the full IMD-documented 15–20 August episode in Mumbai local time.
    windows.append((pd.Timestamp("2025-08-15", tz="Asia/Kolkata").tz_convert("UTC"),
                    pd.Timestamp("2025-08-21", tz="Asia/Kolkata").tz_convert("UTC")))
    merged = []
    for start, stop in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(stop, merged[-1][1]))
        else:
            merged.append((start, stop))
    return merged


def verified_cache(path):
    receipt = path.with_suffix(".source.json")
    if path.exists() or receipt.exists():
        if not path.exists() or not receipt.exists() or read_json(receipt)["sha256"] != digest(path):
            raise ValueError(f"Incomplete or changed acquisition cache: {path}")
        return True
    return False


def acquire_imerg():
    with requests.Session() as session:
        metadata = INPUTS / "imerg_erddap.das"
        if not verified_cache(metadata):
            answer = session.get(IMERG_URL.replace(".csv", ".das"), timeout=(10, 25))
            answer.raise_for_status()
            atomic_output(metadata, lambda path: path.write_bytes(answer.content))
            write_json(metadata.with_suffix(".source.json"), {
                "url": answer.url, "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                "sha256": digest(metadata), "bytes": metadata.stat().st_size,
            })
        match = re.search(r'time_coverage_end "([^"]+)"', metadata.read_text(encoding="utf-8"))
        coverage_end = pd.Timestamp(match[1]) + HALF_HOUR
        for start, stop in pass_windows(read_json(SOURCES)):
            if stop > coverage_end:
                print(f"Outside NOAA mirror time coverage: {start.isoformat()} to {stop.isoformat()}", flush=True)
                continue
            for suffix, latitude, pixels in (("", "[(18.95):(19.25)]", 12), ("_south", "[(18.85)]", 3)):
                acquire_imerg_window(session, start, stop, suffix, latitude, pixels)


def acquire_imerg_window(session, start, stop, suffix, latitude, pixels):
    name = f"{start:%Y%m%dT%H%M}_{stop:%Y%m%dT%H%M}{suffix}.csv"
    path = INPUTS / "imerg" / name
    if verified_cache(path):
        return
    first, last = [instant.strftime("%Y-%m-%dT%H:%M:%SZ") for instant in (start, stop - HALF_HOUR)]
    query = f"precipitation[({first}):({last})]{latitude}[(72.75):(72.95)]"
    response = session.get(f"{IMERG_URL}?{query}", timeout=(10, 70))
    response.raise_for_status()
    frame = pd.read_csv(BytesIO(response.content), skiprows=[1])
    times = pd.DatetimeIndex(pd.to_datetime(frame.time, utc=True).unique()).sort_values()
    expected = pd.date_range(start, stop, freq=HALF_HOUR, inclusive="left")
    if not times.equals(expected) or len(frame) != len(expected) * pixels:
        raise ValueError(f"Unexpected native grid or time coverage for {name}")
    atomic_output(path, lambda target: target.write_bytes(response.content))
    write_json(path.with_suffix(".source.json"), {
        "url": response.url, "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "sha256": digest(path), "observation_start_utc": start.isoformat(),
        "observation_end_exclusive_utc": stop.isoformat(), "bytes": path.stat().st_size,
        "product": "NASA GPM_3IMERGHH V07 via NOAA AOML ERDDAP",
        "variable": "precipitation", "units": "mm/h", "cadence_minutes": 30,
        "native_grid_deg": 0.1, "published_utc": None,
    })
    print(f"{name}: {len(times)} half-hours, {path.stat().st_size} bytes", flush=True)


def acquire_worldcover():
    path = INPUTS / "worldcover_2021_mumbai.tif"
    if verified_cache(path):
        return
    headers = requests.head(WORLDCOVER, timeout=(10, 25))
    headers.raise_for_status()
    full_bytes = int(headers.headers["Content-Length"])
    print(f"WorldCover source tile: {full_bytes:,} bytes. Reading a bounded COG window.", flush=True)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_USE_HEAD="YES",
                      GDAL_HTTP_CONNECTTIMEOUT="10", GDAL_HTTP_TIMEOUT="30"):
        with rasterio.open(f"/vsicurl/{WORLDCOVER}") as source:
            if source.crs.to_epsg() != 4326 or source.count != 1:
                raise ValueError("Unexpected WorldCover grid")
            window = from_bounds(*BBOX, transform=source.transform)
            x, y = int(window.col_off), int(window.row_off)
            w, h = int(window.width + window.col_off - x) + 1, int(window.height + window.row_off - y) + 1
            window = Window(x, y, w, h)
            pixels = source.read(1, window=window)
            profile = dict(driver="GTiff", width=w, height=h, count=1, dtype="uint8", nodata=0,
                           transform=source.window_transform(window), crs=source.crs, compress="deflate")

    def save(target):
        with rasterio.open(target, "w", **profile) as raster:
            raster.write(pixels, 1)

    atomic_output(path, save)
    write_json(path.with_suffix(".source.json"), {
        "url": WORLDCOVER, "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "sha256": digest(path), "source_tile_bytes": full_bytes, "bytes": path.stat().st_size,
        "source_etag": headers.headers.get("ETag"), "source_window": [x, y, w, h],
        "license": "CC BY 4.0", "attribution": "ESA WorldCover project, 2021 v200",
    })


def acquire_opera_inventory():
    path = INPUTS / "opera_2025_cmr.json"
    if verified_cache(path):
        return
    query = {"short_name": "OPERA_L3_DSWX-S1_V1", "bounding_box": ",".join(map(str, BBOX)),
             "temporal": "2025-01-01T00:00:00Z,2025-12-31T23:59:59Z", "page_size": 500}
    response = requests.get(CMR, params=query, timeout=(10, 45))
    response.raise_for_status()
    hits = int(response.headers["CMR-Hits"])
    records = response.json()["items"]
    if hits != len(records):
        raise ValueError("The CMR inventory requires pagination before use")
    items = []
    for record in records:
        umm = record["umm"]
        items.append({
            "granule": umm["GranuleUR"], "concept_id": record["meta"]["concept-id"],
            "temporal_extent": umm["TemporalExtent"], "spatial_extent": umm.get("SpatialExtent"),
            "provider_dates": umm["DataGranule"].get("ProductionDateTime"),
            "provider_sizes": umm["DataGranule"].get("ArchiveAndDistributionInformation"),
            "links": [entry["URL"] for entry in umm["RelatedUrls"] if entry["URL"].endswith(".tif")],
        })
    write_json(path, {"query": query, "hits": hits, "items": items})
    write_json(path.with_suffix(".source.json"), {
        "url": response.url, "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "sha256": digest(path), "bytes": path.stat().st_size,
    })
    print(f"CMR: {hits} candidate OPERA granules", flush=True)


def acquire_persiann():
    directory = INPUTS / "persiann"
    docs = directory / "readme.hrly"
    if not verified_cache(docs):
        response = requests.get(PERSIANN + docs.name, timeout=(10, 20))
        response.raise_for_status()
        atomic_output(docs, lambda target: target.write_bytes(response.content))
        write_json(docs.with_suffix(".source.json"), {
            "url": response.url, "sha256": digest(docs), "bytes": docs.stat().st_size,
            "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        })
    passes = pd.read_parquet(SERIES, columns=["observed_at"]).observed_at.drop_duplicates()
    anchors = {*passes.dt.floor("h"), pd.Timestamp("2025-08-18T00:00:00Z")}
    starts = {end - pd.Timedelta(hours=hour) for end in anchors for hour in range(1, PERSIANN_HOURS + 1)}
    print(f"PERSIANN: {len(starts)} hourly files, about {len(starts) * 1.8:.0f} MB "
          "(up to 4 MB per file).", flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for name in pool.map(acquire_persiann_hour, sorted(starts)):
            if name:
                print(name, flush=True)


def acquire_persiann_hour(start, directory=INPUTS / "persiann"):
    name = f"rgccs1h{start:%y%j%H}.bin.gz"
    path = directory / name
    if verified_cache(path):
        return None
    url = f"{PERSIANN}{start.year}/{name}"
    with requests.get(url, stream=True, timeout=(10, 30)) as answer:
        answer.raise_for_status()
        limit = 4_000_000
        if int(answer.headers.get("Content-Length", 0)) > limit:
            raise ValueError(f"PERSIANN granule exceeds the download budget: {name}")

        def save(target):
            size = 0
            with target.open("wb") as stream:
                for chunk in answer.iter_content(chunk_size=65536):
                    size += len(chunk)
                    if size > limit:
                        raise ValueError(f"PERSIANN granule exceeds the download budget: {name}")
                    stream.write(chunk)

        atomic_output(path, save)
        write_json(path.with_suffix(".source.json"), {
            "url": url, "sha256": digest(path), "bytes": path.stat().st_size,
            "retrieved_utc": datetime.now(timezone.utc).isoformat(), "published_utc": None,
            "interval_start_utc": start.isoformat(), "interval_end_utc": (start + pd.Timedelta(hours=1)).isoformat(),
            "product": "UCI CHRS PERSIANN-CCS hourly archive", "native_grid_deg": .04,
        })
    return name


def acquire_gfs():
    from .gfs_archive import ARCHIVE, capture
    passes = pd.read_parquet(SERIES, columns=["observed_at"]).observed_at.drop_duplicates()
    # The preceding day's 18 UTC cycle has an exact f007 accumulation ending
    # at 01 UTC, just before each of the nine broad-coverage passes.
    cycles = {value.floor("D") - pd.Timedelta(hours=6) for value in passes}
    for cycle in sorted(cycles):
        path = ARCHIVE / f"{cycle:%Y%m%dT%H}_f007.json"
        if path.exists():
            receipt = read_json(path)
            if any(digest(ARCHIVE / row["file"]) != row["sha256"] for row in receipt.get("source_fields", [receipt])):
                raise ValueError(f"Existing GFS receipt failed verification: {path}")
            continue
        capture(cycle.to_pydatetime(), 7)


def acquire_gfm():
    base = INPUTS / "gfm"
    catalog = base / "stac.json"
    if not verified_cache(catalog):
        searches = []
        for window in GFM_WINDOWS:
            params = {"collections": "GFM", "bbox": ",".join(map(str, BBOX)), "datetime": window, "limit": 30}
            response = requests.get(GFM_STAC, params=params, timeout=(10, 30))
            response.raise_for_status()
            data = response.json()
            if any(link.get("rel") == "next" for link in data.get("links", [])):
                raise ValueError("GFM search exceeds the bounded scene budget")
            searches.append({"url": response.url, "datetime": window, "features": data["features"]})
        write_json(catalog, searches)
        write_json(catalog.with_suffix(".source.json"), {
            "url": GFM_STAC, "sha256": digest(catalog), "bytes": catalog.stat().st_size,
            "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        })
    scenes = {item["id"]: item for search in read_json(catalog) for item in search["features"]}
    if len(scenes) > 12:
        raise ValueError(f"Restrict the GFM search before acquiring {len(scenes)} scenes")
    print(f"GFM: {len(scenes)} candidate scenes, up to 5 MB uncompressed per Mumbai layer.", flush=True)
    pending = {}
    for name, scene in sorted(scenes.items()):
        if not re.fullmatch(r"[A-Z0-9_]+", name):
            raise ValueError(f"Unexpected GFM item identifier: {name}")
        for layer in GFM_LAYERS:
            asset = scene["assets"].get(layer)
            if asset is not None:
                pending.setdefault(asset["href"], []).append(base / name / f"{layer}.tif")
    failures = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [(paths[0], pool.submit(cache_gfm_windows, paths, url)) for url, paths in pending.items()]
        for path, result in results:
            try:
                result.result()
            except (requests.RequestException, rasterio.errors.RasterioError, ValueError) as error:
                failures.append(f"{path.parent.name}/{path.name}: {error}")
    if failures:
        raise RuntimeError("GFM acquisition left incomplete layers:\n" + "\n".join(failures))


def cache_gfm_windows(paths, url):
    cached = [path for path in paths if verified_cache(path)]
    source = cached[0] if cached else paths[0]
    gfm_window(source, url)
    receipt = read_json(source.with_suffix(".source.json"))
    if receipt["url"] != url:
        raise ValueError(f"Cached GFM asset URL differs from catalog: {source}")
    for path in paths:
        if not verified_cache(path):
            atomic_output(path, lambda target: copyfile(source, target))
            write_json(path.with_suffix(".source.json"), dict(receipt, shared_crop_from=source.parent.name))


def gfm_window(path, url):
    if verified_cache(path):
        return
    if not url.startswith("https://data.eodc.eu/collections/"):
        raise ValueError(f"Unexpected COG provider for {path.name}")
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_CONNECTTIMEOUT="10", GDAL_HTTP_TIMEOUT="30"):
        with rasterio.open(f"/vsicurl/{url}") as source:
            bounds = transform_bounds("EPSG:4326", source.crs, *BBOX)
            crop = from_bounds(*bounds, transform=source.transform)
            window = crop.round_offsets().round_lengths().intersection(Window(0, 0, source.width, source.height))
            if source.count != 1 or window.width * window.height > 5_000_000:
                raise ValueError(f"Unexpected GFM raster schema or crop size: {url}")
            values = source.read(1, window=window)
            profile = dict(driver="GTiff", width=values.shape[1], height=values.shape[0], count=1,
                           dtype=values.dtype, nodata=source.nodata, transform=source.window_transform(window),
                           crs=source.crs, compress="deflate")

    def save(target):
        with rasterio.open(target, "w", **profile) as raster:
            raster.write(values, 1)

    atomic_output(path, save)
    write_json(path.with_suffix(".source.json"), {
        "url": url, "sha256": digest(path), "bytes": path.stat().st_size,
        "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "source_window": list(window.flatten()), "source_resolution_metres": 20,
    })
    print(f"{path.parent.name}/{path.name}: {path.stat().st_size} bytes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=["imerg", "worldcover", "opera-inventory", "persiann", "gfs", "gfm"])
    source = parser.parse_args().source
    {"imerg": acquire_imerg, "worldcover": acquire_worldcover, "opera-inventory": acquire_opera_inventory,
     "persiann": acquire_persiann, "gfs": acquire_gfs, "gfm": acquire_gfm}[source]()


if __name__ == "__main__":
    main()
