"""Grid and OPERA observation support for Phase 1, independent of the benchmark."""

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import Resampling, reproject
from shapely import box

from .common import CRS, SIZE, WGS84, digest, read_json
from .phase1_acquire import GFM_LAYERS, verified_cache
from .satellite import FILENAME, MIN_COVERAGE, MIN_PIXELS, WATER_FRACTION, raster_grid, read_seasonality

LAND_COVER_CODES = (10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 100)
GRID_BLOCK_CELLS = 8


def validate_grid(grid, boundary):
    if (grid.empty or grid.crs.to_epsg() != int(CRS.split(":")[-1]) or grid.geometry.is_empty.any()
            or not grid.is_valid.all() or not grid.cell_id.is_unique
            or grid.duplicated(["row", "col"]).any()):
        raise ValueError("Expected a valid, uniquely keyed UTM Mumbai grid")
    tiles = [box(col * SIZE, row * SIZE, (col + 1) * SIZE, (row + 1) * SIZE)
             for row, col in zip(grid.row, grid.col)]
    if (not grid.cell_id.eq("43N_" + grid.col.astype(str) + "_" + grid.row.astype(str)).all()
            or not np.allclose(grid.area, grid.area_m2)
            or any(tile.distance(cell) > 0 or cell.difference(tile).area > 1e-4
                   for tile, cell in zip(tiles, grid.geometry))):
        raise ValueError("Cell identifiers or geometries disagree with the grid lattice")
    footprint = grid.geometry.union_all()
    if (abs(grid.area.sum() - footprint.area) > 1 or footprint.symmetric_difference(boundary).area > 1):
        raise ValueError("Grid overlaps or does not cover the supplied ward boundary")


def project_band(source, shape, transform, crs, nodata):
    pixels = np.full(shape, nodata, dtype="uint8")
    reproject(rasterio.band(source, 1), pixels, dst_crs=crs, dst_transform=transform,
              dst_nodata=nodata, resampling=Resampling.nearest)
    return pixels


def fraction(numerator, denominator):
    return np.divide(numerator, denominator, where=denominator > 0,
                     out=np.full(len(numerator), np.nan, dtype=float))


class StudyPixels:
    def __init__(self, grid, seasonality_path, worldcover_path):
        self.grid = grid
        self.cells, self.transform = raster_grid(grid)
        self.total = self.count(self.cells > 0)
        self.seasonality = read_seasonality(seasonality_path, self.cells, self.transform, grid.crs)
        if not verified_cache(worldcover_path):
            raise ValueError("Acquire the bounded ESA WorldCover 2021 raster before processing")
        with rasterio.open(worldcover_path) as source:
            self.cover = project_band(source, self.cells.shape, self.transform, grid.crs, 0)
        self.jrc_known = self.seasonality <= 12
        self.cover_known = np.isin(self.cover, LAND_COVER_CODES)
        self.cover_land = self.cover_known & ~np.isin(self.cover, [80, 90, 95])
        self.reference_known = self.jrc_known & self.cover_known
        # A zero seasonality value is a reference class, not a verified dry observation.
        self.eligible_land = (self.seasonality == 0) & self.cover_land
        self.land_total = self.count(self.eligible_land)
        self.reference_total = self.count(self.reference_known)

    def count(self, mask):
        return np.bincount(self.cells[mask], minlength=len(self.grid) + 1)[1:]

    def static(self):
        grid = self.grid.copy()
        points = gpd.GeoSeries(grid.representative_point(), crs=grid.crs).to_crs(WGS84)
        grid["longitude"], grid["latitude"] = points.x, points.y
        original = grid.set_index(["row", "col"]).elevation_m.where(
            grid.set_index(["row", "col"]).dem_coverage_estimate.ge(.8))
        neighbors = pd.DataFrame({
            (dy, dx): original.reindex(pd.MultiIndex.from_arrays([grid.row + dy, grid.col + dx])).to_numpy()
            for dy in (-1, 0, 1) for dx in (-1, 0, 1)
        })
        grid["relative_elevation_m"] = (original.to_numpy() - neighbors.median(axis=1)).where(
            neighbors.notna().sum(axis=1).ge(5)).to_numpy()
        grid["spatial_block_id"] = ("43N_" + (grid.col // GRID_BLOCK_CELLS).astype(str)
                                    + "_" + (grid.row // GRID_BLOCK_CELLS).astype(str))
        jrc_n, cover_n = self.count(self.jrc_known), self.count(self.cover_known)
        grid["jrc_known_fraction"] = fraction(jrc_n, self.total)
        grid["worldcover_known_fraction"] = fraction(cover_n, self.total)
        grid["reference_known_fraction"] = fraction(self.reference_total, self.total)
        grid["eligible_land_fraction"] = fraction(self.land_total, self.total)
        grid["permanent_water_fraction"] = np.where(
            (jrc_n >= MIN_PIXELS) & (grid.jrc_known_fraction >= MIN_COVERAGE),
            fraction(self.count(self.seasonality == 12), jrc_n), np.nan)
        grid["seasonal_water_fraction"] = np.where(
            (jrc_n >= MIN_PIXELS) & (grid.jrc_known_fraction >= MIN_COVERAGE),
            fraction(self.count((self.seasonality >= 1) & (self.seasonality <= 11)), jrc_n), np.nan)
        grid["worldcover_built_fraction_2021"] = np.where(
            (cover_n >= MIN_PIXELS) & (grid.worldcover_known_fraction >= MIN_COVERAGE),
            fraction(self.count(self.cover == 50), cover_n), np.nan)
        grid["drainage_vintage_verified"] = False
        grid["boundary_vintage_verified"] = False
        return grid


def opera_tiles(catalog_path):
    inventory = []
    for item in read_json(catalog_path)["sources"]:
        path = catalog_path.parent / item["file"]
        match = FILENAME.fullmatch(path.name)
        if match is None or digest(path) != item["sha256"]:
            raise ValueError(f"Unexpected OPERA asset or changed checksum: {path.name}")
        nominal, generated = pd.to_datetime(match.groups(), format="%Y%m%dT%H%M%SZ", utc=True)
        published = pd.Timestamp(item["published_utc"]).tz_convert("UTC")
        with rasterio.open(path) as source:
            tags = source.tags()
            start = pd.Timestamp(tags["RTC_SENSING_START_TIME"]).tz_convert("UTC")
            end = pd.Timestamp(tags["RTC_SENSING_END_TIME"]).tz_convert("UTC")
            if (source.count != 1 or source.nodata != 255 or source.dtypes[0] != "uint8"
                    or not start <= end <= generated <= published
                    or abs(start - nominal) > pd.Timedelta(minutes=2)
                    or abs(start - pd.Timestamp(item["start_utc"])) > pd.Timedelta(minutes=2)
                    or not np.allclose(source.res, [30, 30]) or source.crs.to_epsg() != 32643):
                raise ValueError(f"Unexpected OPERA metadata: {path.name}")
        inventory.append({"file": path.name, "sha256": item["sha256"], "url": item["url"],
                          "tile_id": path.name.split("_")[3],
                          "pass_id": "S1A-" + tags["RTC_ABSOLUTE_ORBIT_NUMBER"],
                          "relative_orbit": int(tags["RTC_TRACK_NUMBER"]),
                          "sensor_start_utc": start, "sensor_end_utc": end, "nominal_utc": nominal,
                          "generated_utc": generated, "published_utc": published,
                          "tile_reported_spatial_coverage": float(tags["SPATIAL_COVERAGE"]),
                          "tile_reported_layover_shadow": float(tags["LAYOVER_SHADOW_COVERAGE"])})
    tiles = pd.DataFrame(inventory).sort_values(["pass_id", "tile_id", "generated_utc", "file"])
    tiles["selected"] = ~tiles.duplicated(["pass_id", "tile_id"], keep="last")
    return tiles.reset_index(drop=True)


def classify_proxy(rows):
    eligible = (rows.eligible_land_pixels.ge(MIN_PIXELS)
                & rows.reference_known_fraction.ge(MIN_COVERAGE)
                & rows.valid_eligible_land_pixels.ge(MIN_PIXELS)
                & rows.eligible_land_observation_coverage.ge(MIN_COVERAGE))
    positive = eligible & rows.temporary_water_fraction.ge(WATER_FRACTION)
    negative = eligible & rows.temporary_water_pixels.eq(0)
    rows["temporary_water_proxy"] = pd.Series(pd.NA, index=rows.index, dtype="Int8")
    rows.loc[positive, "temporary_water_proxy"] = 1
    rows.loc[negative, "temporary_water_proxy"] = 0
    rows["target_status"] = np.select(
        [positive, negative, eligible, rows.reference_known_fraction.lt(MIN_COVERAGE),
         rows.eligible_land_pixels.lt(MIN_PIXELS)],
        ["proxy_detected", "proxy_not_detected", "ambiguous_below_threshold",
         "insufficient_reference", "insufficient_eligible_land"],
        default="insufficient_sensor_coverage")
    rows["observation_confidence"] = np.select(
        [(positive | negative) & rows.eligible_land_observation_coverage.ge(.8), positive | negative],
        ["higher_coverage_proxy", "minimum_coverage_proxy"], default="unlabeled")
    return rows


def opera_flags(study, catalog_path, sources):
    flags = {}
    for asset in sources.itertuples():
        with rasterio.open(catalog_path.parent / asset.file) as source:
            band = project_band(source, study.cells.shape, study.transform, study.grid.crs, 255)
        if not np.isin(band, [0, 1, 250, 251, 255]).all():
            raise ValueError(f"Unsupported OPERA BWTR class code in {asset.file}")
        for code in [0, 1, 250, 251]:
            flags[code] = flags.get(code, np.zeros(band.shape, dtype=bool)) | (band == code)
    return flags


def satellite_observations(study, catalog_path):
    tiles = opera_tiles(catalog_path)
    rows = []
    selected = tiles.loc[tiles.selected]
    for pass_id, sources in selected.groupby("pass_id", sort=True):
        flags = opera_flags(study, catalog_path, sources)
        valid = flags[0] ^ flags[1]
        wet = valid & flags[1]
        valid_n, wet_n = study.count(valid), study.count(wet)
        land_valid = study.count(valid & study.eligible_land)
        land_wet = study.count(wet & study.eligible_land)
        rows.append(pd.DataFrame({
            "cell_id": study.grid.cell_id, "pass_id": pass_id, "observation_source": "NASA OPERA DSWx-S1 V1 BWTR",
            "target_utc": sources.sensor_start_utc.min(), "sensor_end_utc": sources.sensor_end_utc.max(),
            "nominal_asset_utc": sources.nominal_utc.min(), "published_utc": sources.published_utc.max(),
            "local_received_utc": pd.NaT, "relative_orbit": sources.relative_orbit.iloc[0],
            "study_pixels": study.total, "valid_pixels": valid_n, "water_pixels": wet_n,
            "hand_masked_pixels": study.count(~valid & flags[250]),
            "layover_shadow_pixels": study.count(~valid & flags[251]),
            "conflict_pixels": study.count(flags[0] & flags[1]),
            "fill_or_no_tile_pixels": study.count(~(flags[0] | flags[1] | flags[250] | flags[251])),
            "observation_coverage": fraction(valid_n, study.total), "water_fraction": fraction(wet_n, valid_n),
            "eligible_land_pixels": study.land_total, "reference_known_fraction": fraction(study.reference_total, study.total),
            "valid_eligible_land_pixels": land_valid, "temporary_water_pixels": land_wet,
            "eligible_land_observation_coverage": fraction(land_valid, study.land_total),
            "temporary_water_fraction": fraction(land_wet, land_valid),
            "jrc_permanent_water_detected_pixels": study.count(wet & (study.seasonality == 12)),
            "jrc_seasonal_water_detected_pixels": study.count(wet & (study.seasonality >= 1) & (study.seasonality <= 11)),
            "pixel_class_confidence_available": False,
        }))
    return classify_proxy(pd.concat(rows, ignore_index=True)), tiles


def copernicus_gfm_observations(study, directory):
    catalog = directory / "stac.json"
    if not verified_cache(catalog):
        return pd.DataFrame(), []
    searches = read_json(catalog)
    scenes = {item["id"]: item for search in searches for item in search["features"]}
    rows, summaries = [], []
    for scene_id, scene in sorted(scenes.items()):
        arrays, receipts = {}, []
        for layer in GFM_LAYERS:
            path = directory / scene_id / f"{layer}.tif"
            if verified_cache(path):
                with rasterio.open(path) as source:
                    arrays[layer] = project_band(source, study.cells.shape, study.transform, study.grid.crs, 255)
                receipts.append(pd.Timestamp(read_json(path.with_suffix(".source.json"))["retrieved_utc"]))
        if any(layer not in arrays for layer in GFM_LAYERS):
            summaries.append({"scene_id": scene_id, "status": "incomplete_layers"})
            continue
        flood, excluded, normal, confidence, flags = (arrays[layer] for layer in GFM_LAYERS)
        if (any(not np.isin(band, [0, 1, 255]).all() for band in (flood, excluded))
                or not np.isin(normal, [0, 1, 2, 255]).all()):
            raise ValueError(f"Unexpected GFM flood or mask codes in {scene_id}")
        classified = np.isin(flood, [0, 1])
        assessable = classified & (excluded == 0) & (normal == 0) & study.cover_land
        reliable = assessable & (flags == 0)
        detected = reliable & (flood == 1)
        raw_detected = study.count(assessable & (flood == 1))
        relevant_land = study.count(study.cover_land & (normal == 0))
        valid_n, flood_n = study.count(reliable), study.count(detected)
        likelihood_valid = detected & (confidence <= 100)
        likelihood_n = study.count(likelihood_valid)
        likelihood_sum = np.bincount(study.cells[likelihood_valid], weights=confidence[likelihood_valid],
                                     minlength=len(study.grid) + 1)[1:]
        properties = scene["properties"]
        observed = pd.Timestamp(properties["datetime"]).tz_convert("UTC")
        created = pd.Timestamp(properties["created"]).tz_convert("UTC")
        if not observed <= created <= max(receipts):
            raise ValueError(f"Unexpected GFM timestamp order for {scene_id}")
        row = pd.DataFrame({
            "cell_id": study.grid.cell_id, "scene_id": scene_id,
            "target_utc": observed, "product_created_utc": created, "published_utc": pd.NaT,
            "local_received_utc": max(receipts), "source": "Copernicus EMS GFM Observed Flood Extent",
            "study_pixels": study.total, "scene_classified_pixels": study.count(classified),
            "excluded_pixels": study.count(classified & (excluded == 1)),
            "reference_permanent_water_pixels": study.count(classified & (normal == 1)),
            "reference_seasonal_water_pixels": study.count(classified & (normal == 2)),
            "advisory_or_unknown_pixels": study.count(assessable & (flags != 0)),
            "assessable_detected_pixels_before_advisory": raw_detected,
            "eligible_land_pixels": relevant_land, "valid_land_pixels": valid_n,
            "detected_flood_pixels": flood_n, "classifying_coverage": fraction(valid_n, relevant_land),
            "flood_fraction": fraction(flood_n, valid_n),
            "detected_mean_likelihood_pct": fraction(likelihood_sum, likelihood_n),
        })
        rows.append(row)
        summaries.append({"scene_id": scene_id, "status": "processed", "utc": observed.isoformat(),
                          "classified_cells": int(row.scene_classified_pixels.gt(0).sum()),
                          "assessable_cells_without_advisory": int(row.valid_land_pixels.gt(0).sum()),
                          "cells_with_detected_flood": int(row.detected_flood_pixels.gt(0).sum()),
                          "detected_pixels": int(row.detected_flood_pixels.sum()),
                          "excluded_pixels": int(row.excluded_pixels.sum()),
                          "advisory_or_unknown_pixels": int(row.advisory_or_unknown_pixels.sum())})
    return (pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()), summaries
