# Phase 3 · Mumbai Urban Flood Nowcasting application

Mumbai Flood Lab is a simulation-trained machine learning research prototype. It estimates the probability that a cell has at least **2 cm of simulated surface ponding across at least 5% of its eligible modeled land** at the issue time plus **60 minutes**. The state target includes both new and persistent ponding.

## Existing work reused

The application retains the original Flask and Vite/Leaflet stack, the 2,080 ward-clipped 500 m cells, Phase 1's processed geospatial data and Phase 2's materialized rainfall, training, evaluation, model and inference artifacts. The Phase 2 dataset has 1,735,070 rows from 38 archived rainfall sequences, 22 storm groups and 140 rainfall–parameter combinations. The application reads the saved model run `41781531d7f186c27c35`. Phase 3 required no regeneration of the training data, model refits or additional satellite validation.

### Runtime inference

Real rainfall and geography drove the offline hydrological ensemble. The ensemble produced future shallow-ponding labels for supervised training. The runtime joins the selected rainfall inputs to the existing grid by cell ID, applies the selected fitted pipeline and calibration, and derives the class from that model's saved threshold. The runtime inference module imports neither the offline simulator nor the training module.

| Feature set | Fitted configurations | Inputs |
| --- | --- | --- |
| A | Logistic Regression A, Random Forest A, XGBoost A | Latest hourly depth, total over the three completed hours, peak hourly depth, change from the preceding hour |
| B | Logistic Regression B, Random Forest B, XGBoost B | A plus elevation, slope, relief and relative elevation |
| C | Logistic Regression C, **Random Forest C**, XGBoost C | B plus drain distance and density, manhole density and WorldCover built-up fraction |

Random Forest C is the default. Its saved threshold is 0.4765891592 after Platt calibration. The display bands are Low at [0%, 20%), Moderate at [20%, 50%), High at [50%, 75%) and Very high at [75%, 100%]. These visualization bands do not determine the binary class or provide independently assessed safety thresholds.

Model artifacts are checked against the active manifest, feature schema and fitted-library versions. In-memory caches reuse loaded models, prepared rainfall and geography, and up to eight matching batch prediction responses. Prediction cache keys include the issue time, rainfall values or archive revision, model and artifact revision, geography and historical evidence. Large JSON and GeoJSON responses support gzip. Invalid request parameters return HTTP 400, unknown cell IDs return 404, and an unavailable batch or fitted artifact returns 503. No unavailable path creates probabilities.

## Grid coverage and geography

| Status | Cells |
| --- | ---: |
| Existing ward-clipped grid | 2,080 |
| Eligible for fitted-model scoring with complete rainfall | 1,798 |
| Insufficient ordinarily dry land | 274 |
| Missing required static geography | 7 |
| Insufficient DEM coverage | 1 |

Every grid polygon retains its original ID and geometry. The application assigns a ward from the largest positive area of overlap with the 24 supplied ward polygons. The details panel shows the representative coordinates, clipped area, coverage and available terrain, drainage and land-cover values. Excluded cells remain visible, with null classification and probability. Partial archive coverage can temporarily reduce the number of scored cells below 1,798.

## Rainfall modes and provider compatibility

| Mode | Source and behavior |
| --- | --- |
| Historical Replay | NASA GPM IMERG Final V07 at 0.1° and UCI PERSIANN-CCS hourly at 0.04°. Source, IST date and issue time are selected from prepared archives. The current workspace exposes 732 IMERG and 49 PERSIANN issue hours with at least one eligible cell supported by three consecutive observations. The dashboard starts with the complete-coverage issue that has the highest native hourly peak in the local archive. |
| Custom Rainfall Scenario | Three finite nonnegative depths in mm, oldest first. The application applies the same feature definitions and estimates a uniform rainfall scenario across the study grid. |
| Current Rainfall | The application shows the current BMC gauge and regional GFS cache statuses plus the compatibility findings for the satellite providers. Predictions return an explicit unavailable status until there is a compatible timely feed with three consecutive hourly observations. |

Archived and scenario inputs end at the latest completed UTC hour at or before issue, and the forecast target remains exactly 60 minutes after the issue timestamp. A missing native observation stays missing. The rainfall map reports native resolution because many 500 m cells share one rainfall estimate. Archives retain measurement times and source provenance. Original issue-time delivery and publication timestamps are unknown for the prepared rainfall windows. The optional BMC panel retains observed interval ends and local receipt times and flags stale readings.

NASA documents approximately four hours of latency for IMERG Early and months for Final. Early uses a different processing stream and cannot meet the current-hour contract. UCI describes PERSIANN-CCS as available at around a one-hour lag and documents later reprocessing of realtime data. The current hourly granule checks on 3 December 2026 IST could not verify delivery in this environment. Equivalence between timely fields and the reprocessed training archive has not been established. BMC 15-minute point gauges are from a different source and support, and GFS issues numerical forecasts. Both remain weather context. [NASA IMERG V07 documentation](https://gpm.nasa.gov/resources/documents/imerg-v07-technical-documentation) · [UCI PERSIANN data portal](https://chrsdata.eng.uci.edu/dev/) · [PERSIANN primary product description](https://hess.copernicus.org/articles/22/5801/2018/)

## Historical flood information

The application associates 14 source-reviewed site reports from five events and 110 mapped BMC register locations with their original grid IDs. Grid details provide incident counts and dates where reported, registered names, sources and projected distance from the grid representative point to the nearest dated report location. Unreported values stay unknown because the register and news reports lack surveyed wet/dry coverage.

NASA OPERA temporarily wet land counts use the Phase 1 mask and coverage rules. The numerator counts overpasses with temporary water on at least 5% of valid eligible land. The denominator counts sufficiently observed overpasses, including below-threshold water fractions. Where no valid pass exists, the detection frequency is unknown. Copernicus GFM scene counts and coverage are shown separately because the products can share Sentinel-1 observations. The history page provides dates, source reports, pass coverage, rainfall charts and a fitted-model replay link for dates with valid antecedent rainfall.

Historical evidence is contextual. The existing report coverage is sparse and date-level, and the satellite archive has uneven acquisition and publication times. A retrospective citywide count or frequency would use information after some training issue times. There is no sufficiently supported as-of historical feature table to justify a separate model fit during this phase.

## Flask API

| Endpoint | Response |
| --- | --- |
| `GET /api/predictions/options` | Active model selection, nine fitted configurations and thresholds, archive/date/issue choices and rainfall coverage |
| `GET /api/predictions?mode=historical&source=…&issue=…` | One-hour archived-rainfall replay across the grid or a requested `cell_id` |
| `GET /api/predictions?mode=scenario&issue=…&rain_mm=2,8,31` | One-hour inference using three hypothetical hourly depths |
| `GET /api/predictions?mode=current` | Explicit prediction-unavailable state and provider diagnostics |
| `GET /api/layers/grid`, `/wards`, `/drains`, `/manholes` | Existing geographic layers in WGS84 GeoJSON |
| `GET /api/rainfall/current` | Provider readiness, timings, resolution and compatible-input status |
| `GET /api/rainfall/history?source=…&date=YYYY-MM-DD` | Archived native-pixel summary of available hourly rainfall on an IST date |
| `GET /api/history/events` and `/api/history/cells` | Dated reports, register locations, satellite pass catalog and grid evidence |
| `GET /api/history/satellite/<product>?pass=…` | OPERA or GFM observed fractions and coverage for one pass |
| `GET /api/performance/phase2` | Saved simulated-target metrics, confusion matrices, feature importance and separate satellite comparison |
| `GET /api/datasets` and `/api/system` | Dataset resolution, provenance and local availability, and system status |

Prediction rows include coordinates and a GeoJSON feature reference, model and rainfall provenance, issue and target timestamps, horizon, classification threshold, risk band, status, input features and historical evidence. The response also gives a rainfall-window summary and aggregates derived from the predictions. Phase 3 retired the fictional demo endpoint. Phase 4 retired the remaining legacy diagnostic at `/api/weather/screening`.

## Application pages

- **Dashboard** displays the Leaflet map, complete grid, fitted-model probabilities, rainfall inputs, coverage and risk summary. It supports pan, zoom, fullscreen, risk filtering, hover, grid clicks, ID search, and layer switching. Grid details show the binary class and model probability separately.
- **Forecast** displays the shared issue and target times, rainfall history, probability distribution, the sorted forecast, risk filters and ID search. Each row can locate its cell on the map.
- **Historical Events** shows source-reviewed incidents, satellite pass coverage, archived rainfall and historical ML replay.
- **Model Analysis** shows the nine configurations' precision, recall, F1, average precision, ROC-AUC, balanced accuracy, Brier score, IoU, confusion matrices and feature importance.
- **Data Layers** opens probability, rainfall, terrain, infrastructure, built land cover, historical reports, satellite observations and wards on the map. The catalog identifies each dataset's origin, resolution and usage.
- **Project** describes the offline label generation, fitted-model runtime and research limitations.

The prediction selection stays synchronized when navigating between pages. The grid uses a Leaflet Canvas renderer. Infrastructure overlays load on demand, and repeated static requests reuse the browser session cache. The optional street basemap depends on external tile availability.

## Inference and checks

With Random Forest C, a scenario of 2, 8 and 31 mm at 23 August 2025 05:33:11 IST produced 1,798 estimates and 282 exclusions. Inputs were 31 mm in the latest hour, 41 mm over three hours, a peak of 31 mm/h and a 23 mm increase from the preceding hour. The target was 06:33:11 IST. The saved threshold classified 1,656 cells as flooded. At least 50% model probability occurred in 1,653 cells. The maximum probability was 99.87%. The same issue replayed with the local PERSIANN archive also scored 1,798 cells and used the measured archive features.

All 48 Python tests passed, including the 41 existing tests and seven new Phase 3 integration tests. They cover artifact loading, full-grid scoring with all nine configurations, direct fitted probability comparisons, geometry alignment, missing-data responses, exact 60-minute targets, both rainfall archives, risk boundaries, historical evidence and saved evaluation metrics. The Phase 1 verification command checked the 17 recorded output checksums. The production build and Chromium smoke tests passed at desktop and mobile viewport sizes across the six application pages.

## Run and verify

From the project folder on Windows, with the supplied artifacts, Python 3.12 environment and Node.js 22:

```powershell
npm.cmd run build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run-local.ps1
```

Open [Mumbai Flood Lab](http://127.0.0.1:8000/). With a fresh environment, install `requirements.txt` in `.venv` and run `npm.cmd ci` before building. The requirements pin the scikit-learn and XGBoost versions expected by the saved fitted artifacts. See the [Phase 1 report](phase1.md) and [Phase 2 report](phase2.md) for artifact recovery and regeneration.

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -v
.venv/Scripts/python.exe -m flood.phase1 verify
.venv/Scripts/python.exe tests/browser_smoke.py --browser-executable "C:/Program Files/Google/Chrome/Application/chrome.exe"
```

The browser test uses Playwright and an installed Chromium-family browser. Install Playwright in the test environment with `.venv/Scripts/python.exe -m pip install playwright`. The script starts and stops its own loopback Flask server, uses local datasets and blocks external tile requests.

## Research limitations and delivery readiness

The selected model's held-out simulated average precision is 0.9404, F1 is 0.8563, ROC-AUC is 0.9286 and Brier score is 0.1109. These describe the model's agreement with simulation labels. Phase 1 found zero independently verified exact one-hour cell wet/dry observations. Phase 2 reported weak spatial agreement with the held-out OPERA proxy. The [Phase 2 report](phase2.md) preserves those comparisons and the simulator's limits, including absent tide and sewer-conveyance processes and uncertain drainage and soil parameters.

The local application supports delivery and demonstration with historical replay and hypothetical scenarios. Current Rainfall can be demonstrated through its provider availability view. Packaging should retain the Phase 2 model manifest, fitted artifacts, processed geography and rainfall archives with the frontend and Flask server.
