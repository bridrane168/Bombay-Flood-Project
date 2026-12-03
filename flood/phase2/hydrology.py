"""Conservative, offline rainfall–runoff routing on a 90 m lattice."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import Resampling, reproject

from ..common import PROCESSED
from ..satellite import MIN_PIXELS, WATER_FRACTION

# Shallow ponding footprints on the Phase 1 ordinarily dry land mask.
DEPTHS_M = (.01, .02, .05)
FLOOD_DEPTH_M = .02
STEP_SECONDS = 120
PIXEL_AREA = 30 ** 2
TILE_WIDTH = 90


@dataclass(frozen=True)
class Parameters:
    infiltration_mm_h: float
    soil_capacity_mm: float
    initial_soil_fraction: float
    drainage_mm_h: float
    roughness_pervious: float
    depression_mm: float
    outlet_fraction: float


# Fixed candidate/holdout vectors, with one-factor sensitivity relative to P0.
CANDIDATES = {
    "P0": Parameters(9, 32, .40, 8, .08, 2.5, .70),
    "P1": Parameters(3, 18, .75, 3, .13, 1.5, .35),
    "P2": Parameters(16, 45, .20, 14, .05, 4, 1),
    "P3": Parameters(5, 25, .65, 12, .11, 3, .85),
    "P4": Parameters(13, 40, .30, 4, .06, 2, .50),
}
HELD_OUT = {
    "U1": Parameters(4, 38, .50, 6, .10, 2, .45),
    "U2": Parameters(12, 22, .60, 10, .07, 3.5, .90),
}


class Domain:
    def __init__(self, study, drain_density):
        self.study = study
        self.shape = study.cells.shape
        self.ncells = len(study.grid)
        elevation = np.full(self.shape, np.nan, dtype=np.float32)
        with rasterio.open(PROCESSED / "copernicus_mumbai.tif") as source:
            reproject(rasterio.band(source, 1), elevation, dst_crs=study.grid.crs, dst_transform=study.transform,
                      dst_nodata=np.nan, resampling=Resampling.bilinear)
        h, w = self.shape
        rows, cols = np.indices(self.shape)
        coarse_width = (w + 2) // 3
        tile_shape = ((h + 2) // 3, coarse_width)
        tile_id = rows // 3 * coarse_width + cols // 3
        self.land = (study.cells > 0) & study.eligible_land & np.isfinite(elevation)
        tile_count = np.prod(tile_shape)
        self.land_tiles, counts = np.unique(tile_id[self.land], return_counts=True)
        self.n = len(self.land_tiles)
        tile_lookup = np.full(tile_count, -1)
        tile_lookup[self.land_tiles] = np.arange(self.n)
        self.pixel_tiles = tile_lookup[tile_id[self.land]]
        self.pixel_cells = study.cells[self.land] - 1
        self.area = counts * PIXEL_AREA
        self.cell_counts = np.bincount(self.pixel_cells, minlength=self.ncells)

        def mean(values):
            return np.bincount(self.pixel_tiles, weights=values, minlength=self.n) / counts

        self.elevation = mean(elevation[self.land])
        self.built = mean(study.cover[self.land] == 50)
        density = mean(np.asarray(drain_density)[self.pixel_cells])
        self.capture_fraction = -np.expm1(-density / 4)
        # Map the volume of native rain contributed by each 30 m pixel in a routing block.
        # Phase 1's 500 m representative-point assignment is shared by training and replay.
        self.pixel_counts = counts

        known_water = (study.seasonality == 12) | (study.cover == 80)
        wet_ids, wet_counts = np.unique(tile_id[known_water], return_counts=True)
        water_ground = np.nan_to_num(elevation[known_water], nan=0)
        wet_height = np.zeros(tile_count)
        wet_elevations = np.bincount(tile_id[known_water], weights=water_ground, minlength=tile_count)
        wet_height[wet_ids] = wet_elevations[wet_ids] / wet_counts
        wet = np.zeros(tile_count, dtype=bool)
        wet[wet_ids] = wet_counts >= 3
        lookup = tile_lookup.reshape(tile_shape)
        pairs = [(lookup[:, :-1], lookup[:, 1:]), (lookup[:-1, :], lookup[1:, :])]
        self.left, self.right = (np.concatenate([pair[i][(pair[0] >= 0) & (pair[1] >= 0)] for pair in pairs])
                                 for i in range(2))
        water_lookup = np.where(wet & (tile_lookup < 0), np.arange(tile_count), -1).reshape(tile_shape)
        boundaries = [(lookup[:, :-1], water_lookup[:, 1:]), (lookup[:, 1:], water_lookup[:, :-1]),
                      (lookup[:-1, :], water_lookup[1:, :]), (lookup[1:, :], water_lookup[:-1, :])]
        self.outlet, wet_neighbor = (np.concatenate([pair[i][(pair[0] >= 0) & (pair[1] >= 0)]
                                                     for pair in boundaries]) for i in range(2))
        self.outlet_stage = wet_height[wet_neighbor]
        self.edge_width = TILE_WIDTH * np.minimum(self.area[self.left], self.area[self.right]) / TILE_WIDTH ** 2
        self.outlet_width = TILE_WIDTH * self.area[self.outlet] / TILE_WIDTH ** 2

    def force(self, hourly, mapping):
        columns = hourly.columns.get_indexer(mapping.reindex(self.study.grid.cell_id))
        if (columns < 0).any() or hourly.isna().any().any():
            raise ValueError("A scenario requires a complete native rainfall forcing field.")
        # Compress the static pixel-to-native mapping before the hourly matrix multiply.
        flat = self.pixel_tiles * len(hourly.columns) + columns[self.pixel_cells]
        weights = np.bincount(flat, minlength=self.n * len(hourly.columns)).reshape(self.n, -1)
        weights = weights / self.pixel_counts[:, None]
        return hourly.to_numpy() @ weights.T

    def inundated_fraction(self, depth, depth_threshold, observation_mask=None):
        wet = depth[self.pixel_tiles] >= depth_threshold
        counts = self.cell_counts
        if observation_mask is not None:
            supported = observation_mask[self.land]
            counts = np.bincount(self.pixel_cells[supported], minlength=self.ncells)
            wet &= supported
        result = np.bincount(self.pixel_cells[wet], minlength=self.ncells)
        return np.divide(result, counts, out=np.full(self.ncells, np.nan), where=counts >= MIN_PIXELS)


class Balance:
    def __init__(self, domain, parameters):
        g, p = domain, parameters
        self.g, self.p = g, p
        self.surface = np.zeros(g.n)
        pervious = 1 - g.built
        self.capacity = pervious * p.soil_capacity_mm / 1000
        self.infiltration = pervious * p.infiltration_mm_h / 3_600_000
        self.soil = self.capacity * p.initial_soil_fraction
        self.depression = p.depression_mm / 1000
        self.roughness = .015 * g.built + p.roughness_pervious * pervious
        self.drainage = g.capture_fraction * p.drainage_mm_h / 3_600_000
        self.initial = self.soil @ g.area
        self.rain_m3 = self.percolation_m3 = self.drain_m3 = self.outlet_m3 = 0.
        self.minimum_depth_m = self.max_step_residual_m3 = 0.

    def step(self, applied_mm_h, seconds):
        g = self.g
        rain_depth = applied_mm_h * (seconds / 3_600_000)
        previous = (self.surface + self.soil) @ g.area
        self.surface += rain_depth
        percolation = self.soil * -np.expm1(-seconds / 14400)
        self.soil -= percolation
        available = self.capacity - self.soil
        unsaturated = np.divide(available, self.capacity, out=np.zeros(g.n), where=self.capacity > 0)
        infiltration = np.minimum(self.surface, np.minimum(available, self.infiltration * seconds * unsaturated))
        self.soil += infiltration
        self.surface -= infiltration
        drain = np.minimum(self.surface, self.drainage * seconds * -np.expm1(-self.surface / .005))
        self.surface -= drain

        mobile = np.maximum(self.surface - self.depression, 0)
        head = self.surface + g.elevation
        dh = head[g.left] - head[g.right]
        up, down = np.where(dh >= 0, g.left, g.right), np.where(dh >= 0, g.right, g.left)
        conductivity = mobile ** (5 / 3) / self.roughness
        transfer = seconds * g.edge_width * conductivity[up] * np.sqrt(np.abs(dh) / TILE_WIDTH)
        slope = np.maximum(head[g.outlet] - g.outlet_stage, 0) / TILE_WIDTH
        outflow = seconds * self.p.outlet_fraction * g.outlet_width * conductivity[g.outlet] * np.sqrt(slope)
        proposed = (np.bincount(up, weights=transfer, minlength=g.n)
                    + np.bincount(g.outlet, weights=outflow, minlength=g.n))
        # Limit simultaneous exports at each donor to half its mobile volume.
        scale = np.divide(.5 * mobile * g.area, proposed, out=np.ones(g.n), where=proposed > 0)
        np.minimum(scale, 1, out=scale)
        transfer *= scale[up]
        outflow *= scale[g.outlet]
        self.surface += (np.bincount(down, weights=transfer, minlength=g.n)
                         - np.bincount(up, weights=transfer, minlength=g.n)
                         - np.bincount(g.outlet, weights=outflow, minlength=g.n)) / g.area

        rain, deep, sewer, outlet = rain_depth @ g.area, percolation @ g.area, drain @ g.area, outflow.sum()
        self.rain_m3 += rain
        self.percolation_m3 += deep
        self.drain_m3 += sewer
        self.outlet_m3 += outlet
        residual = previous + rain - deep - sewer - outlet - (self.surface + self.soil) @ g.area
        self.max_step_residual_m3 = max(self.max_step_residual_m3, abs(residual))
        self.minimum_depth_m = min(self.minimum_depth_m, float(self.surface.min()), float(self.soil.min()))

    def audit(self):
        total = self.rain_m3 + self.initial
        soil, surface = self.soil @ self.g.area, self.surface @ self.g.area
        residual = total - (self.drain_m3 + self.percolation_m3 + self.outlet_m3 + soil + surface)
        if abs(residual) > max(total, 1) * 1e-9 or self.minimum_depth_m < -1e-12:
            raise ValueError(f"Numerical water balance failed: {residual} m³, depth {self.minimum_depth_m} m")
        return {key: float(value) for key, value in {
            "initial_soil_m3": self.initial, "rain_m3": self.rain_m3, "deep_percolation_m3": self.percolation_m3,
            "drain_m3": self.drain_m3, "outlet_m3": self.outlet_m3, "final_soil_m3": soil,
            "final_surface_m3": surface, "residual_m3": residual, "minimum_storage_m": self.minimum_depth_m,
            "max_step_residual_m3": self.max_step_residual_m3}.items()}


def simulate(domain, hourly, forcing, parameters, extra_times=(), seconds=STEP_SECONDS):
    """Return depth at interval ends and any exact requested sensing instant."""
    balance = Balance(domain, parameters)
    extras = sorted(set(extra_times))
    outputs = {}
    previous = hourly.index[0] - pd.Timedelta(hours=1)
    if (len(forcing) != len(hourly) or seconds <= 0
            or not hourly.index.equals(pd.date_range(hourly.index[0], periods=len(hourly), freq="h"))
            or any(at <= previous or at > hourly.index[-1] for at in extras)):
        raise ValueError("Simulation requires complete, contiguous hourly intervals covering all output times.")
    for end, rates in zip(hourly.index, forcing, strict=True):
        instants = [at for at in extras if previous < at < end] + [end]
        for instant in instants:
            duration = (instant - previous).total_seconds()
            full, partial = divmod(duration, seconds)
            for _ in range(int(full)):
                balance.step(rates, seconds)
            if partial:
                balance.step(rates, partial)
            outputs[instant] = balance.surface.copy()
            previous = instant
    return outputs, balance.audit()
