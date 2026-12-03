"""Explicit acquisition commands for project data sources."""
import argparse
from datetime import date, datetime, timedelta, timezone
from math import floor
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import requests

from .common import BBOX, PROCESSED, RAW, atomic_output, digest, read_json, write_json

COPERNICUS = "https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com"
COPERNICUS_TERMS = "https://registry.opendata.aws/copernicus-dem/"
COPERNICUS_ATTRIBUTION = (
    "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence "
    "and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved"
)
TILES = RAW / "terrain/copernicus"
MOSAIC = PROCESSED / "copernicus_mumbai.tif"
PUBLIC = {
    "register": ("historical/bmc_register.json", "https://dmwebtwo.mcgm.gov.in/api/floodSpot/loadAll"),
    "water-mask": ("water_history/seasonality.tif", "https://storage.googleapis.com/water-world/download2024/VER1-5/seasonality/seasonality_70E_20N_v1_5_2024.tif"),
    "research-2019": ("research_2019/Flood_DSS_ML_Data.zip", "https://zenodo.org/api/records/18486214/files/Flood_DSS_ML_Data.zip/content"),
    "imd-2025": ("historical/imd-2025-08-21.pdf", "https://internal.imd.gov.in/press_release/20250821_pr_4236.pdf"),
    "iflows": ("historical/iflows-mumbai.pdf", "https://www.nccr.gov.in/sites/default/files/iflmumbai_2.pdf"),
}


def public_input(source):
    relative, url = PUBLIC[source]
    path = RAW / relative
    receipt = path.with_suffix(".source.json")
    expected = read_json(receipt)["sha256"] if receipt.is_file() else None

    def validate(file):
        if expected is not None and digest(file) != expected:
            raise ValueError(f"Checksum mismatch for research input {relative}")
        if source == "register":
            rows = read_json(file)
            if not isinstance(rows, list) or not rows or not {"featureId", "lat", "longC"}.issubset(rows[0]):
                raise ValueError("Unexpected registry response")
        elif source == "water-mask":
            import rasterio

            with rasterio.open(file) as raster:
                if raster.count != 1 or raster.crs is None:
                    raise ValueError("Expected one georeferenced seasonality band")
        elif source == "research-2019":
            with ZipFile(file) as archive:
                if archive.testzip() is not None:
                    raise ValueError("Research archive is corrupt")
        else:
            with file.open("rb") as document:
                if document.read(5) != b"%PDF-":
                    raise ValueError("Expected a PDF source document")

    if path.is_file():
        validate(path)
    else:
        options = {"json": {}, "headers": {"Origin": "https://dm.mcgm.gov.in"}} if source == "register" else {}
        method = "POST" if source == "register" else "GET"
        with requests.request(method, url, stream=True, timeout=(10, 45), **options) as response:
            response.raise_for_status()

            def save(stage):
                with stage.open("wb") as output:
                    for chunk in response.iter_content(1024 * 1024):
                        output.write(chunk)
                validate(stage)

            atomic_output(path, save)
    if not receipt.is_file():
        write_json(receipt, {"url": url, "sha256": digest(path), "verified_utc": datetime.now(timezone.utc).isoformat()})
    print(f"Verified {relative}")


def tiles_for(bounds):
    west, south, east, north = bounds
    for lat in range(floor(south), floor(north) + 1):
        for lon in range(floor(west), floor(east) + 1):
            ns, ew = ("N" if lat >= 0 else "S"), ("E" if lon >= 0 else "W")
            yield f"Copernicus_DSM_COG_10_{ns}{abs(lat):02d}_00_{ew}{abs(lon):03d}_00_DEM"


def mosaic_tiles(paths, bounds):
    import rasterio
    from rasterio.merge import merge

    parents = list(paths)
    if not parents or any(not parent.is_file() for parent in parents):
        raise ValueError("Place the required Copernicus tiles before mosaicking")
    with rasterio.open(parents[0]) as first:
        if first.crs.to_epsg() != 4326:
            raise ValueError("Expected WGS84 Copernicus source tiles")
        profile = first.profile.copy()
    raster, transform = merge(parents, bounds=bounds, target_aligned_pixels=True, nodata=-9999)
    profile.update(driver="GTiff", transform=transform, height=raster.shape[1],
                   width=raster.shape[2], nodata=-9999, compress="deflate", tiled=False)
    profile.pop("blockxsize", None)
    profile.pop("blockysize", None)

    def save(output):
        with rasterio.open(output, "w", **profile) as target:
            target.write(raster)
            target.update_tags(source=COPERNICUS_TERMS, vertical_datum="EGM2008", vertical_units="m",
                               attribution=COPERNICUS_ATTRIBUTION)

    atomic_output(MOSAIC, save)


def copernicus(bounds, local_only, accessed_on):
    import rasterio

    # Pad for slope gradients and a small buffer around the dashboard's default extent.
    west, south, east, north = bounds
    padded = (west - .005, south - .005, east + .005, north + .005)
    if not (-180 <= padded[0] < padded[2] <= 180 and -90 <= padded[1] < padded[3] <= 90
            and east - west <= 2 and north - south <= 2):
        raise ValueError("Provide a valid study bounding box no larger than 2° on either axis")
    sources = {}
    for stem in tiles_for(padded):
        path = TILES / f"{stem}.tif"
        url = f"{COPERNICUS}/{stem}/{stem}.tif"
        if not path.exists() and not local_only:
            def save(output):
                with requests.get(url, stream=True, timeout=(15, 60)) as response:
                    response.raise_for_status()
                    with output.open("wb") as stream:
                        for block in response.iter_content(chunk_size=1024 * 1024):
                            stream.write(block)
                    with rasterio.open(output) as tile:
                        if tile.count != 1 or tile.crs.to_epsg() != 4326 or min(tile.width, tile.height) < 1000:
                            raise ValueError("Unexpected GLO-30 tile metadata")
            atomic_output(path, save)
        sources[path] = {"url": url, "sha256": digest(path), "bytes": path.stat().st_size}
    mosaic_tiles(sources.keys(), padded)
    receipt = {"source": COPERNICUS_TERMS, "product": "Copernicus DEM GLO-30 Public (DSM, AWS COG)",
               "accessed_on": accessed_on, "local_placement": local_only, "bounds_requested": padded,
               "vertical_datum": "EGM2008", "vertical_units": "m", "mosaic_sha256": digest(MOSAIC),
               "attribution": COPERNICUS_ATTRIBUTION,
               "sources": {path.name: info for path, info in sources.items()}}
    write_json(PROCESSED / "copernicus_mumbai.json", receipt)
    print(f"Prepared {len(sources)} Copernicus tiles and {MOSAIC.name}")


def utc_boundary(value):
    if len(value) == 10:
        return datetime.combine(date.fromisoformat(value), datetime.min.time(), tzinfo=timezone.utc)
    time = datetime.fromisoformat(value)
    if time.utcoffset() != timedelta(0) or time.minute not in (0, 30) or time.second or time.microsecond:
        raise ValueError("Use UTC ISO 8601 boundaries on half-hour marks, or YYYY-MM-DD")
    return time


def imerg(args):
    import earthaccess
    from .rasters import rain_file

    start, end = utc_boundary(args.start), utc_boundary(args.end)
    if not timedelta(0) < end - start <= timedelta(days=31):
        raise ValueError("Use a UTC window of up to 31 days with exclusive end")
    if args.download and not earthaccess.login(strategy=args.login).authenticated:
        raise ValueError("Earthdata did not authenticate. Check the login and authorize GES DISC.")
    stop = end - timedelta(microseconds=1)
    hits = earthaccess.search_data(short_name="GPM_3IMERGHH", version="07",
                                   temporal=(start.isoformat(), stop.isoformat()),
                                   bounding_box=tuple(args.bbox))
    hits = [item for item in hits if start <= datetime.fromisoformat(
        item["umm"]["TemporalExtent"]["RangeDateTime"]["BeginningDateTime"]) < end]
    if not hits:
        raise ValueError("Earthdata returned no matching granules")
    print(f"Found {len(hits)} granules within the requested UTC window", flush=True)
    if not args.download:
        return
    expected = int((end - start) / timedelta(minutes=30))
    if len(hits) != expected:
        raise ValueError(f"Expected {expected} original half-hour granules, found {len(hits)}")
    destination = RAW / "imerg"
    destination.mkdir(parents=True, exist_ok=True)
    from .common import ROOT
    existing = {file.name: file for file in [*(ROOT / "GPM_3IMERGHH_07").glob("*.HDF5"),
                                             *destination.glob("*.HDF5")]}
    for offset in range(0, len(hits), 48):
        with TemporaryDirectory(dir=destination, prefix=".download-") as staging:
            batch = hits[offset:offset + 48]
            # Original granules retain content timestamps and HDF5 schema.
            links = []
            for item in batch:
                granule_links = [url for url in item.data_links() if url.startswith("https://")
                                 and url.endswith(".HDF5")]
                if len(granule_links) != 1:
                    raise ValueError("Expected one HTTPS HDF5 source link per granule")
                url = granule_links[0]
                if url.rsplit("/", 1)[-1] not in existing:
                    links.append(url)
            if not links:
                continue
            downloaded = earthaccess.download(links, local_path=staging, threads=4)
            if len(downloaded) != len(links):
                raise RuntimeError("One or more authenticated downloads failed. Retry the same date window.")
            for result in downloaded:
                path = Path(result)
                meta, *_ = rain_file(path)
                interval_start = datetime.fromisoformat(meta["start_utc"])
                if start <= interval_start < end:
                    target = destination / path.name
                    if not target.exists():
                        path.rename(target)
                    existing[path.name] = target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="source", required=True)
    dem = sub.add_parser("copernicus")
    dem.add_argument("--bbox", type=float, nargs=4, default=BBOX)
    dem.add_argument("--local-only", action="store_true")
    dem.add_argument("--accessed-on", type=lambda value: date.fromisoformat(value).isoformat(), required=True)
    nasa = sub.add_parser("imerg")
    nasa.add_argument("--bbox", type=float, nargs=4, default=BBOX)
    nasa.add_argument("--start", required=True)
    nasa.add_argument("--end", required=True)
    nasa.add_argument("--login", choices=["interactive", "netrc", "environment"], default="interactive")
    nasa.add_argument("--download", action="store_true")
    public = sub.add_parser("public")
    public.add_argument("dataset", choices=PUBLIC)
    args = parser.parse_args()
    if args.source == "copernicus":
        copernicus(tuple(args.bbox), args.local_only, args.accessed_on)
    elif args.source == "imerg":
        imerg(args)
    else:
        public_input(args.dataset)


if __name__ == "__main__":
    main()

