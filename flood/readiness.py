"""Check evidence and issue-time alignment before model training."""

import json

import pandas as pd

from .common import PROCESSED
from .model import (ARCHIVE, CURRENT, Unavailable, approved_evidence, assemble, label_rows,
                    partitions, read_rain, utc)


def audit():
    live = {"status": "waiting for gauge feed", "required_for_training": False}
    if CURRENT.is_file():
        snapshot = pd.read_parquet(CURRENT, columns=["end_utc"])
        live.update(status="snapshot present" if len(snapshot) else "no complete half-hour intervals",
                    cell_intervals=len(snapshot),
                    last_interval_end=snapshot.end_utc.max().isoformat() if len(snapshot) else None)
    report = {"observations": {}, "storms": {}, "provenance": {}, "archive": {}, "join": {},
              "live": live}
    labels = None
    try:
        labels = label_rows()
        report["observations"] = {"status": "ready", "rows": len(labels),
                                  "wet": int(labels.flooded.eq(1).sum()), "dry": int(labels.flooded.eq(0).sum())}
    except Unavailable as error:
        report["observations"] = {"status": "blocked", "detail": str(error)}
    if labels is not None:
        try:
            train, validation, test = partitions(labels)
            report["storms"] = {"status": "ready", "independent_periods": labels.event_id.nunique(),
                                "training": sorted(train.event_id.unique()),
                                "validation": sorted(validation.event_id.unique()),
                                "test": sorted(test.event_id.unique())}
        except Unavailable as error:
            report["storms"] = {"status": "blocked", "detail": str(error),
                                "candidate_periods": labels.event_id.nunique()}
    else:
        report["storms"] = {"status": "blocked", "detail": "Verified observations are required"}
    records = None
    try:
        metadata, records = approved_evidence()
        report["provenance"] = {"status": "ready"}
    except Unavailable as error:
        report["provenance"] = {"status": "blocked", "detail": str(error)}
    if not ARCHIVE.is_file():
        report["archive"] = {"status": "blocked", "detail": "Historical issue-time gauge archive is missing"}
    elif records is None:
        report["archive"] = {"status": "blocked", "detail": "Verify input provenance to validate the archive"}
    else:
        try:
            issue_feed = records["issue_rain"]
            rain = read_rain(ARCHIVE, issue_feed["product_id"], expected_grid=metadata["grid"]["sha256"])
            report["archive"] = {"status": "ready", "interval_rows": len(rain)}
            if labels is not None:
                grid = pd.read_parquet(PROCESSED / "grid.parquet")
                if not labels.cell_id.isin(grid.cell_id).all():
                    raise Unavailable("Observations refer to cells outside the current grid")
                joined, complete = assemble(labels, rain, grid, issue_feed["lag_minutes"])
                report["join"] = {"status": "sample ready" if complete.any() else "blocked",
                                  "periods": [{"event": event, "observations": len(part),
                                               "with_complete_issue_time_inputs": int(complete.loc[part.index].sum())}
                                              for event, part in joined.groupby("event_id")]}
                if report["storms"]["status"] == "ready":
                    training_ready = all(
                        part.event_id.nunique() >= 2 and part.flooded.nunique() == 2
                        for name in ("training", "validation", "test")
                        for part in [joined.loc[complete & joined.event_id.isin(report["storms"][name])]])
                    validity = utc(pd.Series([records[k]["valid_from_utc"]
                                              for k in ("boundary", "terrain", "drainage")]), "Layer validity")
                    report["join"]["training_splits_ready"] = bool(training_ready and labels.issue_utc.min() >= validity.max())
        except Unavailable as error:
            if report["archive"].get("status") == "ready":
                report["join"] = {"status": "blocked", "detail": str(error)}
            else:
                report["archive"] = {"status": "blocked", "detail": str(error)}
    if not report["join"]:
        report["join"] = {"status": "blocked", "detail": "Needs reviewed observations and a verified gauge archive"}
    return report


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
