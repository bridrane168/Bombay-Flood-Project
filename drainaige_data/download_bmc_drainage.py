import requests
import json
import os
import pandas as pd
import geopandas as gpd
from shapely.geometry import shape

# ============================================================
# BMC MUMBAI GIS SERVICE
# ============================================================

BASE_URL = (
    "https://prsrvgisapp.mcgm.gov.in/"
    "server/rest/services/mcgm/"
    "MCGMGIS_Departments_Master_All_Layers/MapServer"
)

DRAIN_LAYER = 7
MANHOLE_LAYER = 6

OUTPUT_DIR = "drainage_data"

os.makedirs(OUTPUT_DIR, exist_ok=True)


# ============================================================
# FUNCTION TO DOWNLOAD A BMC LAYER
# ============================================================

def download_layer(layer_id, layer_name):

    print("\n" + "=" * 60)
    print(f"Downloading: {layer_name}")
    print("=" * 60)

    query_url = f"{BASE_URL}/{layer_id}/query"

    # --------------------------------------------------------
    # STEP 1: Get all OBJECTIDs
    # --------------------------------------------------------

    params = {
        "where": "1=1",
        "returnIdsOnly": "true",
        "f": "json"
    }

    print("Getting feature IDs...")

    response = requests.get(
        query_url,
        params=params,
        timeout=60
    )

    response.raise_for_status()

    data = response.json()

    if "objectIds" not in data:
        print("ERROR:")
        print(data)
        return

    object_ids = data["objectIds"]

    print(f"Total features found: {len(object_ids)}")

    if len(object_ids) == 0:
        print("No features found.")
        return

    # --------------------------------------------------------
    # STEP 2: Download features in batches
    # --------------------------------------------------------

    all_features = []

    batch_size = 200

    for start in range(0, len(object_ids), batch_size):

        batch_ids = object_ids[start:start + batch_size]

        where_clause = (
            "OBJECTID IN ("
            + ",".join(map(str, batch_ids))
            + ")"
        )

        params = {
            "where": where_clause,
            "outFields": "*",
            "returnGeometry": "true",
            "outSR": "4326",
            "f": "geojson"
        }

        print(
            f"Downloading {start + 1} - "
            f"{min(start + batch_size, len(object_ids))}"
        )

        response = requests.get(
            query_url,
            params=params,
            timeout=120
        )

        response.raise_for_status()

        batch_data = response.json()

        features = batch_data.get("features", [])

        all_features.extend(features)

    print(f"Downloaded features: {len(all_features)}")

    # --------------------------------------------------------
    # STEP 3: Save GeoJSON
    # --------------------------------------------------------

    geojson = {
        "type": "FeatureCollection",
        "features": all_features
    }

    geojson_path = os.path.join(
        OUTPUT_DIR,
        f"{layer_name}.geojson"
    )

    with open(
        geojson_path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            geojson,
            f,
            ensure_ascii=False
        )

    print(f"Saved: {geojson_path}")

    # --------------------------------------------------------
    # STEP 4: Convert to GeoDataFrame
    # --------------------------------------------------------

    gdf = gpd.GeoDataFrame.from_features(
        all_features,
        crs="EPSG:4326"
    )

    # --------------------------------------------------------
    # STEP 5: Save CSV
    # --------------------------------------------------------

    csv_gdf = gdf.copy()

    # Convert geometry into WKT text
    csv_gdf["geometry_wkt"] = csv_gdf.geometry.astype(str)

    # Remove actual geometry column
    csv_gdf = csv_gdf.drop(
        columns=["geometry"],
        errors="ignore"
    )

    csv_path = os.path.join(
        OUTPUT_DIR,
        f"{layer_name}.csv"
    )

    csv_gdf.to_csv(
        csv_path,
        index=False
    )

    print(f"Saved: {csv_path}")

    # --------------------------------------------------------
    # STEP 6: Print basic information
    # --------------------------------------------------------

    print("\nDataset information:")
    print("--------------------")
    print(f"Rows    : {len(gdf)}")
    print(f"Columns : {len(gdf.columns)}")
    print("\nColumns:")

    for column in gdf.columns:
        print(" -", column)

    print("\nDONE!")


# ============================================================
# DOWNLOAD STORM WATER DRAINS
# ============================================================

download_layer(
    DRAIN_LAYER,
    "storm_water_drains"
)


# ============================================================
# DOWNLOAD STORM WATER MANHOLES
# ============================================================

download_layer(
    MANHOLE_LAYER,
    "storm_water_manholes"
)


print("\n")
print("=" * 60)
print("ALL BMC DRAINAGE DATA DOWNLOADED SUCCESSFULLY")
print("=" * 60)