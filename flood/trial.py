"""Capture one prospective forecast or input failure for later scoring."""

import argparse
from datetime import datetime, timezone
from uuid import uuid4

from .api import app
from .common import HORIZON, REPORTS, write_json


def record():
    started = datetime.now(timezone.utc)
    response = app.test_client().get("/api/predictions", query_string={"horizon": HORIZON})
    completed = datetime.now(timezone.utc)
    snapshot = {
        "requested_at_utc": started.isoformat(),
        "recorded_at_utc": completed.isoformat(),
        "http_status": response.status_code,
        "forecast": response.get_json(silent=True),
    }
    path = REPORTS / "forecast_trials" / f"{started:%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}.json"
    write_json(path, snapshot)
    return path, response.status_code


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    path, status = record()
    print(f"Recorded forecast attempt (HTTP {status}) to {path}")
