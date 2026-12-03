"""Frozen-model retrospective OPERA comparison, maps and reliability diagrams."""

import geopandas as gpd
import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize

from ..common import PROCESSED, REPORTS, atomic_output, read_json, write_json
from .dataset import parquet, proxy_partitions
from .features import HORIZON_DELTA, OUT, P1, PERSIANN, read_archives
from .inference import load_model, payload, replay
from .training import metrics

FIGURES = REPORTS / "phase2"


def comparison_map(grid, pass_id, issue, target, model_id, path):
    fig, axes = plt.subplots(1, 2, figsize=(9, 7), layout="constrained")
    for ax in axes:
        grid.plot(ax=ax, color="#e2e6e8", edgecolor="none")
        ax.set_axis_off()
    valid = grid.probability.notna()
    grid[valid].plot(column="probability", cmap="magma", vmin=0, vmax=1, ax=axes[0], edgecolor="none")
    axes[0].set_title("ML probability of simulated ponding")
    fig.colorbar(ScalarMappable(norm=Normalize(0, 1), cmap="magma"), ax=axes[0], location="bottom",
                 shrink=.75, pad=.01, ticks=np.linspace(0, 1, 6))
    not_detected = grid.observed_proxy.eq(0).fillna(False)
    detected = grid.observed_proxy.eq(1).fillna(False)
    if not_detected.any():
        grid[not_detected].plot(color="#a3c5bc", ax=axes[1], label="Eligible non-detection")
    if detected.any():
        grid[detected].plot(color="#762552", ax=axes[1], label="Detected temporary water")
    axes[1].set_title("OPERA temporary-water proxy")
    axes[1].text(.5, -.04, "Purple · detected    Green · non-detection\nGrey · excluded or unavailable",
                 transform=axes[1].transAxes, ha="center", va="top", fontsize=9)
    issue_local, target_local = (time.tz_convert("Asia/Kolkata").strftime("%d %b %Y %H:%M:%S")
                                 for time in (issue, target))
    fig.suptitle(f"Mumbai · {pass_id}\n{model_id.replace('_', ' ')} · {issue_local} to {target_local} IST",
                 fontweight="bold")
    atomic_output(path, lambda target: fig.savefig(target, dpi=160))
    plt.close(fig)


def reliability_plot(report):
    fig, axes = plt.subplots(3, 3, figsize=(10, 9), sharex=True, sharey=True, layout="constrained")
    for ax, (model_id, entry) in zip(axes.flat, report["models"].items()):
        points = entry["reliability"]
        ax.plot([0, 1], [0, 1], linestyle="--", color="#a4adb8", linewidth=1)
        ax.scatter([row["mean_probability"] for row in points],
                   [row["observed_positive_fraction"] for row in points],
                   s=[16 + 32 * np.sqrt(row["n"] / entry["test"]["n"]) for row in points], color="#70458c")
        ax.set_title(model_id.replace("_", " ") + f" · Brier {entry['test']['brier']:.3f}", fontsize=9)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
    fig.supxlabel("Mean estimated probability within bin")
    fig.supylabel("Observed fraction of simulated labels within bin")
    fig.suptitle("Reliability on held-out simulated targets", fontweight="bold")
    atomic_output(FIGURES / "reliability.png", lambda target: fig.savefig(target, dpi=165))
    plt.close(fig)


def evaluate():
    archives = read_archives()
    grid = gpd.read_parquet(OUT / "geography.parquet").set_index("cell_id")
    observations = pd.read_parquet(P1 / "satellite_observations.parquet")
    _, passes = proxy_partitions()
    bundle, selected = load_model()
    reports, datasets = [], []
    for overpass in passes.query("partition == 'held_out'").itertuples():
        target = overpass.target_utc
        issue = target - HORIZON_DELTA
        predicted, _ = replay(issue, source=PERSIANN, archives=archives, geography=grid)
        observed = observations[observations.pass_id.eq(overpass.pass_id)].set_index("cell_id")
        observed = observed[["temporary_water_proxy", "target_status", "eligible_land_observation_coverage",
                             "observation_confidence"]].rename(columns={"temporary_water_proxy": "observed_proxy"})
        merged = predicted.join(observed, validate="one_to_one")
        scored = merged.probability.notna()
        evaluated = merged.loc[scored & merged.observed_proxy.notna()]
        reports.append({
            "pass_id": overpass.pass_id, "issue_utc": issue.isoformat(), "target_utc": target.isoformat(),
            "rain_history_end_utc": issue.floor("h").isoformat(), "available_predictions": int(scored.sum()),
            "phase1_eligible_proxy": int(merged.observed_proxy.notna().sum()),
            "model_unavailable_with_proxy": int((~scored & merged.observed_proxy.notna()).sum()),
            "metrics": metrics(evaluated.observed_proxy, evaluated.probability, selected["threshold"])
            if len(evaluated) else None,
        })
        merged["pass_id"] = overpass.pass_id
        datasets.append(merged)
        if scored.any():
            mapped = grid[["geometry"]].join(merged)
            comparison_map(mapped, overpass.pass_id, issue, target, bundle["model_id"],
                           FIGURES / f"{overpass.pass_id}.png")
            local = mapped.to_crs(epsg=4326).reset_index()
            atomic_output(FIGURES / f"{overpass.pass_id}.geojson",
                          lambda path: path.write_text(local.to_json(na="null"), encoding="utf-8"))
    all_rows = pd.concat(datasets).reset_index()
    parquet(OUT / "held_out_satellite_predictions.parquet", all_rows)
    valid = all_rows.dropna(subset=["observed_proxy", "probability"])
    history = read_json(PROCESSED / "historical_waterlogging.json")
    report = {
        "scope": "Retrospective one-hour agreement with eligible OPERA temporary-water detections/non-detections.",
        "original_rainfall_delivery": "unknown", "verified_urban_forecast_evaluation": "unavailable",
        "model": bundle["model_id"], "model_run": bundle["run"], "threshold": selected["threshold"],
        "passes": reports, "pooled_metrics": metrics(valid.observed_proxy, valid.probability, selected["threshold"])
        if len(valid) else None,
        "historical_incident_reports": {
            "total_occurrences": len(history["occurrences"]),
            "precision": pd.Series([item["precision"] for item in history["occurrences"]]).value_counts().to_dict(),
            "use": "Historical occurrence context only. Date-only incident evidence has no exact wet/dry survey.",
        },
    }
    write_json(OUT / "satellite_comparison.json", report)
    reliability_plot(read_json(OUT / "evaluation.json"))
    # Export both runtime modes, using the same artifact loader and prediction interface as Flask.
    issue = pd.Timestamp(reports[0]["issue_utc"])
    historical, meta = replay(issue, source=PERSIANN, geography=grid, archives=archives)
    scenario, scenario_meta = replay(issue, depths=[2, 8, 31], geography=grid)
    write_json(FIGURES / "historical_inference.json", payload(historical, meta))
    write_json(FIGURES / "hypothetical_inference.json", payload(scenario, scenario_meta))
    print(f"Compared {len(valid)} eligible predictions across {len(reports)} held-out OPERA passes", flush=True)
