import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw"
PROCESSED = ROOT / "data/processed"
REPORTS = ROOT / "reports/generated"
MODELS = ROOT / "models"
CRS = "EPSG:32643"
BBOX = (72.77, 18.88, 72.99, 19.29)
SIZE = 500
HORIZON = 60
WGS84 = "EPSG:4326"
DRAINS = ROOT / "drainage_data/storm_water_drains.geojson"
MANHOLES = ROOT / "drainage_data/storm_water_manholes.geojson"
WINDOWS = (1, 2, 6, 12, 48, 24)
RAIN_FEATURES = [f"rain_{window * 30}m_mm" for window in WINDOWS] + [
    "rain_peak_3h_mm_per_h", "rain_change_30m_mm"]
DRAIN_FEATURES = ["drain_distance_m", "drain_density_km_km2", "manholes_per_km2"]
TERRAIN_FEATURES = ["elevation_m", "slope_deg", "relief_m"]
FEATURES = RAIN_FEATURES + DRAIN_FEATURES + TERRAIN_FEATURES
LEGACY_FEATURES = RAIN_FEATURES[:5] + DRAIN_FEATURES + TERRAIN_FEATURES


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def atomic_output(path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as temporary:
        staging = Path(temporary.name)
    try:
        writer(staging)
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def write_json(path, value):
    atomic_output(path, lambda temp: temp.write_text(
        json.dumps(value, indent=2, allow_nan=False), encoding="utf-8"
    ))


def paths():
    rainfall = sorted(list((ROOT / "GPM_3IMERGHH_07").glob("*.HDF5")) +
                      list((RAW / "imerg").glob("*.HDF5")))
    dem = RAW / "terrain/dem.tif"
    if not dem.exists():
        mosaic = PROCESSED / "copernicus_mumbai.tif"
        dem = mosaic if mosaic.exists() else next((ROOT / "terrain").glob("*.tiff"))
    return rainfall, dem


def raster_worker(task, output, *args):
    python = os.environ.get("MUMBAI_RASTER_PYTHON", sys.executable)
    subprocess.run([python, "-m", "flood.rasters", task, str(output)],
                   input=json.dumps(list(map(str, args))), text=True, cwd=ROOT, check=True)

