from datetime import date
from functools import lru_cache
import gzip
import re

from flask import Flask, jsonify, request, send_from_directory
import geopandas as gpd
import numpy as np
import pandas as pd
from sklearn import __version__ as sklearn_version

from . import application
from .common import FEATURES, HORIZON, LEGACY_FEATURES, MODELS, PROCESSED, RAW, ROOT, WGS84, digest, read_json
from .model import (ARCHIVE, CURRENT, Unavailable, approved_evidence, assemble, label_rows,
                    observation_path, read_rain, required, utc)
from .satellite import REPORT as SATELLITE_REPORT, SCORES, SERIES, TEMPORARY_SERIES, WATER_REFERENCE
from .history import HISTORY, add_context
from .weather import GFS_FEATURE, ROOT as WEATHER, conditions, issue_time_hours
from .bmc_rain import live_summary
from .phase2.features import HORIZON_DELTA, HOUR, IMERG, PERSIANN, OUT as PHASE2_OUT, scenario_features, utc as prediction_utc
from .phase2.inference import MODEL_PATTERN, PredictionUnavailable, load_manifest

app = Flask(__name__, static_folder=None)
DIST = ROOT / "dist"
CELL = re.compile(r"43N_\d+_\d+")
VERSION = re.compile(r"\d{8}T\d{6}Z-[a-f0-9]{8}")
ISSUE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}"
                   r"(?::[0-9]{2}(?:\.[0-9]{1,9})?)?(?:[Zz]|[+-][0-9]{2}:?[0-9]{2})")


@lru_cache(maxsize=8)
def gzip_body(data):
    return gzip.compress(data, compresslevel=4, mtime=0)


@app.after_request
def compress_api(response):
    if (response.mimetype in {"application/json", "application/geo+json"}
            and not response.direct_passthrough and response.calculate_content_length() > 2048):
        response.vary.add("Accept-Encoding")
        if request.accept_encodings["gzip"] > 0:
            data = response.get_data()
            cacheable = response.mimetype == "application/geo+json" or request.endpoint == "predict"
            response.set_data(gzip_body(data) if cacheable else gzip.compress(data, compresslevel=4, mtime=0))
            response.headers["Content-Encoding"] = "gzip"
    return response


def unavailable(error):
    return jsonify(status="unavailable", detail=str(error), model_version=None,
                   data_timestamp=None, forecast_horizon_minutes=HORIZON), 503


@app.errorhandler(404)
def not_found(_error):
    return jsonify(status="not_found", detail="This route or resource does not exist."), 404


def bad_request(detail):
    return jsonify(status="invalid_request", detail=detail), 400


@lru_cache(maxsize=12)
def cached_table(path, _modified, geometry):
    return (gpd if geometry else pd).read_parquet(path)


@lru_cache(maxsize=32)
def checked_digest(path, _modified, _size):
    return digest(path)


def table_file(name):
    path = required(PROCESSED / f"{name}.parquet")
    metadata = read_json(required(PROCESSED / "metadata.json"))
    stat = path.stat()
    if checked_digest(path, stat.st_mtime_ns, stat.st_size) != metadata.get("output_sha256", {}).get(path.name):
        raise Unavailable("Processed layers and metadata differ. Finish or rerun preprocessing.")
    return path, stat.st_mtime_ns


def table(name, geometry=False):
    path, modified = table_file(name)
    return cached_table(path, modified, geometry)


def times(values):
    return [value.tz_convert("UTC").isoformat() for value in sorted(values.unique())]


def satellite_artifacts():
    report = read_json(required(SATELLITE_REPORT))
    paths = [(required(path), key) for path, key in ((SERIES, "series_sha256"), (SCORES, "scores_sha256"))]
    grid, _ = table_file("grid")
    paths.append((grid, "grid_sha256"))
    if report.get("status") != "satellite_water_benchmark":
        raise Unavailable("Satellite benchmark report is invalid.")
    tables = []
    for path, key in paths:
        stat = path.stat()
        if checked_digest(path, stat.st_mtime_ns, stat.st_size) != report.get(key):
            raise Unavailable("Satellite benchmark artifacts differ. Rerun python -m flood.satellite.")
        if path != grid:
            tables.append(cached_table(path, stat.st_mtime_ns, False))
    return report, *tables


@app.errorhandler(Unavailable)
def prerequisite(error):
    if request.path.startswith("/api/satellite/"):
        return jsonify(status="unavailable", detail=str(error)), 503
    return unavailable(error)


def model_report():
    active = read_json(required(MODELS / "active.json"))
    version = active.get("version", "")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise Unavailable("Active model version is invalid")
    path = MODELS / version
    report = read_json(required(path / "evaluation.json"))
    meta, records = approved_evidence()
    rain = records["issue_rain"]
    if (report.get("status") != "held_out_event_evaluation" or report.get("version") != version
            or report.get("selected") not in report.get("test", {})
            or report.get("grid_sha256") != meta["grid"]["sha256"]
            or report.get("product_id") != rain["product_id"] or report.get("lag_minutes") != rain["lag_minutes"]
            or report.get("forecast_horizon_minutes") != HORIZON
            or report.get("features") not in (FEATURES, LEGACY_FEATURES, [*FEATURES, GFS_FEATURE])
            or digest(observation_path()) != report.get("labels_sha256")
            or digest(required(RAW / "provenance.json")) != report.get("static_evidence_sha256")
            or digest(required(ARCHIVE)) != report.get("archive_sha256")
            or digest(required(path / "model.joblib")) != report.get("model_sha256")
            or report.get("scikit_learn") != sklearn_version):
        raise Unavailable("Active evaluation or model is incompatible with the current environment or source data")
    if GFS_FEATURE in report["features"]:
        for name, checksum in report.get("forecast_snapshots", {}).items():
            if not re.fullmatch(r"\d{8}T\d{12}Z\.json", name):
                raise Unavailable("Invalid forecast snapshot reference in the active evaluation")
            source = required(WEATHER / "snapshots" / name)
            stat = source.stat()
            if checked_digest(source, stat.st_mtime_ns, stat.st_size) != checksum:
                raise Unavailable("Named-run forecast inputs differ from the active evaluation")
    return path, report


@app.get("/api/status")
def status():
    notes = []
    metadata_path = PROCESSED / "metadata.json"
    meta = read_json(metadata_path) if metadata_path.exists() else None
    if not meta:
        notes.append("Processed layers are unavailable. Run python -m flood.process.")
    elif meta["grid"]["boundary"] != "supplied boundary":
        notes.append("The map uses a provisional study rectangle. It includes water and areas outside municipal limits.")
    labels = False
    try:
        label_rows()
        labels = True
    except Unavailable:
        notes.append("Verified historical flood labels are unavailable.")
    model = None
    forecast_available = False
    try:
        _, model = model_report()
    except Unavailable:
        notes.append("No compatible model with held-out event evaluation is available.")
    if model:
        try:
            _, _, inputs = current_input(model, table("grid", True))
            forecast_available = not inputs.empty
            if not forecast_available:
                notes.append("No cells have complete and timely model inputs.")
        except Unavailable as error:
            notes.append(str(error))
    last = meta["rainfall"]["last_end_utc"] if meta else None
    stale = bool(last and pd.Timestamp.now(tz="UTC") - pd.Timestamp(last) > pd.Timedelta(hours=2))
    if stale:
        notes.append("The IMERG archive is historical and stale for nowcasting.")
    return jsonify(status="research" if meta else "preprocessing_required",
                   forecast_horizon_minutes=HORIZON, notes=notes, rainfall_stale=stale,
                   metadata=meta, labels_available=labels, model_version=model["version"] if model else None,
                   performance_available=model is not None, forecast_available=forecast_available)


@app.get("/api/catalog")
def catalog():
    payload = read_json(ROOT / "data/catalog.json")
    metadata = PROCESSED / "metadata.json"
    try:
        satellite, _, _ = satellite_artifacts()
    except Unavailable:
        satellite = None
    try:
        labels = label_rows()
    except Unavailable:
        labels = None
    if metadata.is_file():
        meta = read_json(metadata)
        for item in payload["datasets"]:
            if item["id"] == "opera-dswx" and satellite is not None:
                item.update(status="downloaded and evaluated", origin="NASA Earthdata archive",
                            coverage=f"{satellite['n_sources']} tiles from June–September 2025; "
                                     f"{satellite['observed_passes']} overpasses meet local coverage rules.")
            if item["id"] == "imerg-expanded" and meta["rainfall"]["intervals"] > 48:
                data = meta["rainfall"]
                item.update(origin="new raw source", status="processed",
                            coverage=f"{data['intervals']} intervals; ends {data['first_end_utc']} to {data['last_end_utc']}; {data['gaps_over_30_min']} gaps")
            if item["id"] == "labels" and labels is not None:
                item.update(origin="reviewed local input", status="label schema and review fields passed",
                            path=observation_path().relative_to(ROOT).as_posix(),
                            coverage=f"{len(labels)} cell observations in {labels.event_id.nunique()} periods; "
                                     f"{labels.observed_at.min().isoformat()} to {labels.observed_at.max().isoformat()}")
            if item["id"] == "issue-rain" and (ARCHIVE.exists() or CURRENT.exists()):
                files = [path.name for path in [ARCHIVE, CURRENT] if path.exists()]
                item.update(origin="local placement", status="input present; training and serving verify schema and availability",
                            coverage="Files placed: " + ", ".join(files))
            if item["id"] == "boundary" and meta["grid"]["boundary"] == "supplied boundary":
                item.update(origin="new raw placement", status="supplied polygon processed; see provenance review",
                            coverage=f"{meta['grid']['count']} clipped 500 m cells")
    return jsonify(payload)


@app.get("/api/times")
def available_times():
    try:
        events = {key: times(part.observed_at) for key, part in label_rows().groupby("event_id")}
    except Unavailable:
        events = {}
    rain = table("rain")
    valid = rain.dropna(subset=["rate_mm_h"])
    focus = valid.loc[valid.rate_mm_h.idxmax(), "end_utc"].isoformat() if not valid.empty else None
    observed, estimated, masked = [], [], []
    try:
        report, observations, estimates = satellite_artifacts()
        observed, estimated = times(observations.observed_at), times(estimates.observed_at)
        if report.get("masked_experiment") and TEMPORARY_SERIES.is_file():
            masked = observed
    except Unavailable:
        pass
    return jsonify(rainfall=times(rain.end_utc), rainfall_focus=focus, historical=events,
                   satellite_observed=observed, satellite_estimates=estimated, satellite_masked=masked)


@lru_cache(maxsize=8)
def layer_bytes(name, modified):
    frame = cached_table(PROCESSED / f"{name}.parquet", modified, True).to_crs(WGS84)
    return frame.to_json(drop_id=True)


@app.get("/api/layers/<name>")
def layer(name):
    if name == "grid":
        try:
            geojson = application.grid_collection(application.grid_version())
        except application.PREPARED_ERRORS as error:
            return unavailable(f"Prediction geography unavailable: {error}")
        return app.response_class(geojson, mimetype="application/geo+json")
    if name == "wards":
        try:
            boundary = application.wards(application.revision(application.WARDS,
                                                               application.WARDS.with_suffix(".source.json")))
        except application.PREPARED_ERRORS as error:
            return unavailable(f"Ward boundaries unavailable: {error}")
        return app.response_class(boundary.to_json(drop_id=True), mimetype="application/geo+json")
    if name not in {"drains", "manholes"}:
        return not_found(None)
    _, modified = table_file(name)
    return app.response_class(layer_bytes(name, modified), mimetype="application/geo+json")


def timestamp_parameter(key, aligned=True):
    value = request.args.get(key)
    if value is None:
        raise ValueError(f"Supply {key} as an ISO 8601 timestamp with a timezone.")
    try:
        return utc(pd.Series([value]), key, aligned=aligned).iloc[0]
    except Unavailable as error:
        raise ValueError(str(error)) from None


@app.get("/api/rainfall")
def rainfall():
    try:
        at = timestamp_parameter("end")
    except ValueError as error:
        return bad_request(str(error))
    rows = table("rain")
    subset = rows[rows.end_utc.eq(at)]
    if subset.empty:
        return jsonify(status="not_found", detail="No rainfall at this interval end."), 404
    mapped = table("rain_cells").merge(subset[["native_index", "rate_mm_h"]], on="native_index")
    return jsonify(status="retrospective", data_timestamp=at.isoformat(), unit="mm/h",
                   native_resolution_deg=.1, analysis_label="IMERG Final archive, 30-minute mean rate",
                   values={key: float(value) for key, value in zip(mapped.cell_id, mapped.rate_mm_h)
                           if np.isfinite(value)})


@app.get("/api/historical")
def historical():
    try:
        at = timestamp_parameter("observed_at")
    except ValueError as error:
        return bad_request(str(error))
    event = request.args.get("event", "").strip()
    if not event:
        return bad_request("Supply an event identifier.")
    labels = label_rows()
    subset = labels[labels.observed_at.eq(at) & labels.event_id.eq(event)]
    if subset.empty:
        return jsonify(status="not_found", detail="No verified observations for this event and time."), 404
    cells = set(table("grid", True).cell_id)
    if not subset.cell_id.isin(cells).all():
        raise Unavailable("Historical labels reference an incompatible grid")
    available = subset.set_index("cell_id")
    return jsonify(status="verified_observations", data_timestamp=at.isoformat(), event_id=event,
                   values=available.flooded.to_dict(),
                   evidence=available[["source", "geometry_ref", "confidence", "limitations",
                                       "coverage_basis"]].to_dict(orient="index"))


@app.get("/api/satellite/<kind>")
def satellite_layer(kind):
    if kind not in {"observed", "estimates", "masked"}:
        return not_found(None)
    try:
        at = timestamp_parameter("at", aligned=False)
    except ValueError as error:
        return bad_request(str(error))
    report, observations, estimates = satellite_artifacts()
    observed = kind != "estimates"
    rows = observations if observed else estimates
    if kind == "masked":
        path = required(TEMPORARY_SERIES)
        stat = path.stat()
        if checked_digest(path, stat.st_mtime_ns, stat.st_size) != report.get("masked_experiment", {}).get("series_sha256"):
            raise Unavailable("Masked radar results differ from their evaluation report.")
        rows = cached_table(path, stat.st_mtime_ns, False)
    subset = rows.loc[rows.observed_at.eq(at)].set_index("cell_id")
    if subset.empty:
        return jsonify(status="not_found", detail="No satellite results for this overpass."), 404
    if observed:
        return jsonify(status="satellite_observation", data_timestamp=at.isoformat(),
                       values=subset.water_fraction.to_dict(), coverage=subset.coverage.to_dict(),
                       source="NASA OPERA DSWx-S1 V1" if kind == "observed" else "NASA OPERA with JRC water mask")
    return jsonify(status="satellite_held_out_estimate", data_timestamp=at.isoformat(),
                   values=subset.score.to_dict(), model_version=report["selected"],
                   prior_date=subset.prior_observed_at.map(lambda value: value.isoformat()).to_dict(),
                   source="Mumbai retrospective satellite benchmark")


@app.get("/api/satellite/performance")
def satellite_performance():
    report, _, _ = satellite_artifacts()
    return jsonify(report)


@app.get("/api/satellite/reference/<kind>")
def water_reference(kind):
    if kind not in ("permanent", "seasonal"):
        return bad_request("Choose permanent or seasonal water.")
    report, _, _ = satellite_artifacts()
    path = required(WATER_REFERENCE)
    stat = path.stat()
    if checked_digest(path, stat.st_mtime_ns, stat.st_size) != report.get("masked_experiment", {}).get("reference_sha256"):
        raise Unavailable("JRC reference needs rebuilding. Run python -m flood.satellite.")
    rows = cached_table(path, stat.st_mtime_ns, False).set_index("cell_id")
    return jsonify(status="water_seasonality_reference", reference_year=2024, data_timestamp=None,
                   values=rows[kind].to_dict(), coverage=rows.known_coverage.to_dict())


def historical_mapping():
    payload = read_json(required(HISTORY))
    grid, _ = table_file("grid")
    stat = grid.stat()
    if checked_digest(grid, stat.st_mtime_ns, stat.st_size) != payload["grid_sha256"]:
        raise Unavailable("Historical mapping needs rebuilding for the current grid. Run python -m flood.history.")
    return payload


@app.get("/api/observations")
def observations():
    payload = historical_mapping()
    add_context(payload["occurrences"], table("rain"), table("rain_cells").set_index("cell_id").native_index)
    return jsonify(payload)


@app.get("/api/weather")
def weather():
    return jsonify(**conditions(), gauges=live_summary())


@app.get("/api/predictions/readiness")
def prediction_readiness():
    from .readiness import audit

    return jsonify(audit())


@app.get("/api/predictions/options")
def phase2_options():
    try:
        return jsonify(application.options())
    except application.PREPARED_ERRORS as error:
        return unavailable(f"Prediction options unavailable: {error}")


@app.get("/api/rainfall/current")
def current_rainfall():
    return jsonify(application.current_rainfall())


@app.get("/api/rainfall/history")
def rainfall_history():
    source = request.args.get("source")
    if source not in (IMERG, PERSIANN):
        return bad_request("Select an archived IMERG or PERSIANN rainfall product.")
    try:
        selected = date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        return bad_request("Supply the historical date as YYYY-MM-DD (IST).")
    try:
        return jsonify(application.rainfall_on_date(source, selected))
    except application.PREPARED_ERRORS as error:
        return unavailable(f"Historical rainfall unavailable: {error}")


@app.get("/api/history/events")
def history_events():
    return jsonify(application.events())


@app.get("/api/history/cells")
def history_cells():
    try:
        return jsonify(status="contextual_evidence",
                       cells=application.history(application.history_version(), application.grid_version()))
    except application.PREPARED_ERRORS as error:
        return unavailable(f"Historical evidence unavailable: {error}")


@app.get("/api/history/satellite/<product>")
def history_satellite(product):
    if product not in application.SATELLITE:
        return not_found(None)
    pass_id = request.args.get("pass")
    if not pass_id:
        return bad_request("Supply a satellite pass identifier.")
    try:
        return jsonify(application.satellite_pass(product, pass_id))
    except KeyError:
        return not_found(None)
    except application.PREPARED_ERRORS as error:
        return unavailable(f"Satellite evidence unavailable: {error}")


@app.get("/api/datasets")
def datasets():
    try:
        return jsonify(datasets=application.datasets())
    except application.PREPARED_ERRORS as error:
        return unavailable(f"Dataset information unavailable: {error}")


@app.get("/api/system")
def system_status():
    try:
        frame = application.grid(application.grid_version())
        manifest = load_manifest()
        live = application.current_rainfall()
        return jsonify(status="research_prototype", total_cells=len(frame),
                       eligible_cells=int(frame.eligibility.eq("eligible").sum()),
                       forecast_horizon_minutes=HORIZON, selected_model=manifest["selected"],
                       prediction_target=application.TARGET, current_rainfall=live["status"],
                       training_label_provenance=application.PROVENANCE)
    except application.PREPARED_ERRORS as error:
        return unavailable(f"Prediction system inputs unavailable: {error}")


@app.get("/api/performance/phase2")
def phase2_performance():
    try:
        manifest = load_manifest()
        report = read_json(PHASE2_OUT / "evaluation.json")
        if report["run"] != manifest["run"] or report["selected"] != manifest["selected"]:
            raise ValueError("Evaluation does not match the active Phase 2 run.")
        models = {}
        for key, artifact in manifest["models"].items():
            item = report["models"][key]
            if artifact["test"] != item["test"] or artifact["features"] != item["features"]:
                raise ValueError("Evaluation metrics and feature contract differ from the model manifest.")
            fields = ("features", "algorithm", "configuration", "threshold", "calibration",
                      "test", "internal_importance", "internal_importance_method", "permutation_importance_ap")
            models[key] = {field: item.get(field) for field in fields}
    except application.PREPARED_ERRORS as error:
        return unavailable(f"Phase 2 evaluation unavailable: {error}")
    satellite_path = PHASE2_OUT / "satellite_comparison.json"
    try:
        satellite = read_json(satellite_path)
        if satellite["model_run"] != manifest["run"]:
            satellite = None
    except application.PREPARED_ERRORS:
        satellite = None
    return jsonify(status="simulation_trained_evaluation", run=report["run"], selected=report["selected"],
                   simulated={key: model["test"] for key, model in report["models"].items()},
                   models=models, dataset=report["dataset"], satellite=satellite)


@app.get("/api/performance")
def performance():
    try:
        _, report = model_report()
    except Unavailable as error:
        return unavailable(error)
    return jsonify(report)


@app.get("/api/performance/spatial")
def spatial():
    path, _ = model_report()
    data = pd.read_parquet(required(path / "spatial.parquet"))
    return jsonify(status="held_out_event_evaluation", cells=data.to_dict(orient="records"))


def current_input(report, grid):
    features = report.get("features", FEATURES)
    forecast = None
    now = pd.Timestamp.now(tz="UTC")
    issue = now.floor("30min")
    if GFS_FEATURE in features:
        issue = now.floor("h")
        earliest = (issue - pd.Timedelta(hours=12)).strftime("%Y%m%dT%H%M%S%fZ")
        latest = issue.strftime("%Y%m%dT%H%M%S%fZ")
        paths = [path for path in (WEATHER / "snapshots").glob("*.json") if earliest <= path.stem <= latest]
        try:
            forecast, _ = issue_time_hours((read_json(path) for path in paths), tuple(report["forecast_point"]))
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise Unavailable(f"Named-run weather is invalid or incompatible: {error}") from error
        if issue not in forecast:
            raise Unavailable("No matching one-hour GFS forecast was received by the current issue cutoff")
    cutoff = issue - pd.Timedelta(minutes=report["lag_minutes"])
    rain = read_rain(CURRENT, report["product_id"], expected_mapping=report.get("rainfall_mapping_id"),
                     expected_grid=report["grid_sha256"])
    if not (rain.index.get_level_values("end_utc") == cutoff).any():
        raise Unavailable(f"Current rain feed is stale or missing the expected interval end {cutoff.isoformat()}")
    requests = pd.DataFrame({"cell_id": grid.cell_id, "issue_utc": issue})
    merged, complete = assemble(requests, rain, grid, report["lag_minutes"], features, forecast)
    return issue, cutoff, merged[complete]


@app.get("/api/predictions")
def predict():
    if request.args.get("horizon", str(HORIZON)) != str(HORIZON):
        return bad_request("The supported forecast horizon is 60 minutes.")
    cell_id = request.args.get("cell_id")
    if cell_id is not None and not CELL.fullmatch(cell_id):
        return bad_request("Invalid study cell ID.")
    mode = request.args.get("mode", "live")
    if mode in ("live", "current"):
        context = application.current_rainfall()
        return jsonify(**context, prediction_mode="current", forecast_horizon_minutes=HORIZON,
                       prediction_target=application.TARGET), 503
    if mode not in ("historical", "scenario"):
        return bad_request("Select historical or scenario prediction mode.")
    model = request.args.get("model")
    if model is not None and not MODEL_PATTERN.fullmatch(model):
        return bad_request("Select a fitted Phase 2 model identifier.")
    issue_text = request.args.get("issue", "")
    if not ISSUE.fullmatch(issue_text):
        return bad_request("Provide an ISO 8601 issue timestamp with an explicit timezone.")
    source = request.args.get("source") if mode == "historical" else None
    if mode == "historical" and source not in (IMERG, PERSIANN):
        return bad_request("Select an archived IMERG or PERSIANN rainfall product.")
    try:
        issue = prediction_utc(issue_text).as_unit("ns")
        if issue > pd.Timestamp.max.tz_localize("UTC") - HORIZON_DELTA or (
                issue < pd.Timestamp.min.tz_localize("UTC").ceil("h") + 2 * HOUR):
            return bad_request("Issue timestamp is outside the supported forecast calendar.")
    except (TypeError, ValueError, OverflowError):
        return bad_request("Provide a valid issue timestamp within the supported forecast calendar.")
    try:
        depths = tuple(float(x) for x in request.args.get("rain_mm", "").split(",")) if mode == "scenario" else None
        if depths is not None:
            scenario_features(pd.Index([]), issue, depths)
    except (TypeError, ValueError) as error:
        return bad_request(str(error))
    try:
        if cell_id is not None and cell_id not in application.grid(application.grid_version()).index:
            return jsonify(status="not_found", detail="Study cell not found."), 404
        body, scored = application.prediction(issue, mode, source, depths, cell_id, model)
    except PredictionUnavailable as error:
        return unavailable(error)
    except application.PREPARED_ERRORS as error:
        return unavailable(f"Prepared prediction inputs unavailable: {error}")
    return app.response_class(body, status=200 if scored else 503, mimetype="application/json")


@app.get("/assets/<path:filename>")
def assets(filename):
    return send_from_directory(DIST / "assets", filename)


@app.get("/documentation/<phase>")
def documentation(phase):
    if phase not in {"phase1", "phase2", "phase3", "phase4"}:
        return not_found(None)
    return send_from_directory(ROOT / "docs", phase + ".md", mimetype="text/plain")


@app.get("/")
def home():
    if not (DIST / "index.html").is_file():
        return unavailable("Build the frontend with npm run build.")
    return send_from_directory(DIST, "index.html")

