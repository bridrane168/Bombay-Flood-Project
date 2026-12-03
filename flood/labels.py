"""Align reviewed point and polygon observations to the study grid."""
import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd

from .common import PROCESSED, atomic_output, digest, write_json
from .model import GENERATED_LABELS, required, utc
from .process import read_geo

FIELDS = ["event_id", "observed_at", "flooded", "confidence", "review_status",
          "source", "geometry_ref", "limitations", "coverage_basis"]


def normalize(source, output):
    grid_path = required(PROCESSED / "grid.parquet")
    grid = gpd.read_parquet(grid_path)
    frame = read_geo(source, {"Point", "Polygon", "MultiPolygon"}).to_crs(grid.crs)
    if not set(FIELDS).issubset(frame.columns):
        raise ValueError(f"Reviewed GeoJSON fields required: {', '.join(FIELDS)}")
    frame["observed_at"] = utc(frame.observed_at, "Observation times", aligned=True)
    fields = FIELDS + (["available_at"] if "available_at" in frame else [])
    if (not frame.flooded.isin([0, 1]).all() or not frame.review_status.eq("verified").all()
            or not frame.confidence.isin(["high", "medium"]).all()
            or any(frame[key].fillna("").astype(str).str.strip().eq("").any()
                   for key in ["event_id", "source", "geometry_ref", "limitations", "coverage_basis"])):
        raise ValueError("Each observation requires reviewed provenance and affirmative spatial coverage")
    rows = []
    outside = 0
    for item in frame.itertuples(index=False):
        geometry = item.geometry
        matches = list(grid.sindex.query(geometry, predicate="intersects"))
        if geometry.geom_type == "Point":
            if item.flooded == 0:
                raise ValueError("A dry point does not establish full-cell dry coverage")
            matches = [min(matches)] if matches else []
        elif item.flooded == 1:
            matches = [index for index in matches if grid.geometry.iloc[index].intersection(geometry).area > 0]
        else:
            matches = [index for index in matches if geometry.covers(grid.geometry.iloc[index])]
        if not matches:
            outside += 1
        for index in matches:
            cell = grid.geometry.iloc[index]
            rows.append({
                "cell_id": grid.cell_id.iloc[index], **{key: getattr(item, key) for key in fields},
                "spatial_support": ("point" if geometry.geom_type == "Point" else
                                    "flood_extent" if item.flooded else "surveyed_dry_extent"),
                "spatial_support_fraction": cell.intersection(geometry).area / cell.area,
            })
    results = pd.DataFrame(rows)
    if results.empty:
        raise ValueError("No reviewed geometry provided eligible coverage in the current study grid")
    if results.duplicated(["cell_id", "observed_at"]).any():
        raise ValueError("Overlapping observations for a cell/time require adjudication before normalization")
    atomic_output(output, lambda target: results.to_csv(target, index=False))
    write_json(output.with_suffix(".json"), {
        "input": str(source), "sha256": digest(source), "grid_sha256": digest(grid_path),
        "output_sha256": digest(output), "records": len(results), "unmatched_geometries": outside,
        "policy": "Positive line-free point or polygon coverage; dry polygon must cover the full clipped cell",
    })
    print(f"Aligned {len(results)} reviewed cell observations; {outside} inputs had no eligible cells")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=GENERATED_LABELS)
    args = parser.parse_args()
    normalize(args.input, args.output)
