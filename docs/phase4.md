# Phase 4 · Mumbai Flood Lab completion report

Phase 1 built the Mumbai data and geospatial contracts. Phase 2 produced simulated targets and nine fitted models. Phase 3 integrated Flask and the map. Phase 3.5 delivered the current browser design. Phase 4 finalized the local application, startup checks, runtime validation, response caching and demonstration materials. [Phase 1](phase1.md) · [Phase 2](phase2.md) · [Phase 3](phase3.md) · [Frontend redesign](frontend_redesign.md)

## Delivered application

The default historical example is NASA IMERG Final from 18 July 2021 at 03:30 IST with a target of 04:30 IST. Random Forest C remains the selected default. The runtime uses the supplied active manifest, nine fitted artifacts, original geography, historical evidence, prepared rainfall and earlier evaluation outputs. The study retains 2,080 polygons, 1,798 eligible cells and 282 exclusions. The exclusions are 274 cells with insufficient ordinarily dry land, seven with missing static features and one with insufficient DEM coverage. Rainfall gaps can reduce replay coverage. [Data sources](../README.md#dataset-inventory) · [Geography and API](architecture.md)

Historical Replay uses the local IMERG and PERSIANN archives, with 732 and 49 selectable issue hours respectively. Custom Rainfall Scenario applies the same feature definitions to three hypothetical hourly depths. Current Rainfall reports provider readiness and returns HTTP 503 for predictions in the absence of three compatible timely observations. The Flask API returns calibrated fitted probabilities, binary classes, display risk, summary counts, historical context and explicit unavailable rows. The six frontend pages provide the interactive map, forecast controls and table, observations, evaluation, data layers and project information.

## Model and data record

The saved corpus comprises **1,735,070 rows**, **38 historical rainfall sequences**, **22 storm groups**, **140 rainfall–parameter runs**, 950,514 simulated positives and 784,556 negatives. The held-out simulated partition contains 656,270 rows from six storm groups. Actual geographical features come from BMC municipal and drainage inventories, Copernicus DEM, WorldCover and JRC. Actual historical inputs and evidence come from IMERG, PERSIANN, BMC reports, OPERA and GFM. The offline simulator supplies the future ponding target.

The nine fitted candidates are Logistic Regression A/B/C, Random Forest A/B/C and XGBoost A/B/C. A comprises four rainfall features. B adds four terrain features. C adds four drainage and built-up land features. The artifact run is `41781531d7f186c27c35`. [Dataset statistics](../data/processed/phase2/dataset_provenance.json) · [Artifact manifest](../models/phase2/41781531d7f186c27c35/manifest.json)

| Fitted model | Held-out simulated average precision | Held-out simulated F1 |
| --- | ---: | ---: |
| Logistic Regression A | 0.8049 | 0.7698 |
| Logistic Regression B | 0.8636 | 0.8179 |
| Logistic Regression C | 0.8716 | 0.8151 |
| Random Forest A | 0.7993 | 0.7798 |
| Random Forest B | 0.9205 | 0.8448 |
| **Random Forest C** | **0.9404** | **0.8563** |
| XGBoost A | 0.7960 | 0.7816 |
| XGBoost B | 0.9248 | 0.8473 |
| XGBoost C | 0.9419 | 0.8594 |

Random Forest C also recorded precision 0.8170, recall 0.8995, ROC-AUC 0.9286, balanced accuracy 0.8323, Brier 0.1109 and IoU 0.7487 at its stored threshold of 0.4765891592. The separately preserved pooled OPERA proxy comparison reported AP 0.0804 on 7,701 matched cells. The Model Analysis page uses the saved evaluation artifact and compares its primary fields against the active model manifest. [All eight metrics and training details](ml_methodology.md#final-simulated-target-evaluation) · [Saved evaluation](../data/processed/phase2/evaluation.json)

## Reliability and performance

The API validates timezone-aware issue timestamps, the supported calendar, model IDs, horizon and representable nonnegative rainfall features. A custom-scenario range message uses saved per-feature minima and maxima for the recorded corpus, including its held-out partitions. Valid scenario values and fitted probabilities pass through unchanged. The launcher verifies local geography, drainage data, archive mappings, the default example, the built frontend and all nine model bundles. Hash navigation handles unknown routes. The legacy weather screening route was retired and contextual weather status is still available.

Forecast cache entries now retain compact JSON bytes. An eight-entry compression cache serves repeat JSON forecast and GeoJSON payloads. Model, archive, grid and evidence revisions participate in forecast cache keys, and the fitted artifact is checked before cached response reuse. Existing batch scoring, cached prepared inputs, persistent Leaflet Canvas rendering, page chunks, table pagination and lazy infrastructure overlays passed the audit. The final Vite output is about 450 kB on disk, including the lazily loaded map, research views, water reference and evaluation curves.

| Request with gzip and a warm cache | Before Phase 4, median | After Phase 4, median | Gzip bytes before → after |
| --- | ---: | ---: | ---: |
| Default full-grid replay | 232.4 ms | 13.2 ms | 418,124 → 409,901 |
| Full-grid custom scenario | 243.2 ms | 12.4 ms | 408,801 → 402,773 |
| Grid GeoJSON | 102.2 ms | 3.3 ms | 523,365 → 523,365 |
| Drains GeoJSON | 164.5 ms | 6.9 ms | 786,121 → 786,121 |
| Manholes GeoJSON | 159.5 ms | 6.9 ms | 574,207 → 574,207 |

Timings use the Flask test client on the project workstation and six repeated requests after the first one for each route and encoding. They include response generation, exclude browser and network latency, and describe a warm cache. Cold loads still perform artifact checks, model scoring where needed and initial encoding.

## Verification

| Check | Result |
| --- | --- |
| `python -B -m unittest discover -s tests -v` | 49 passed. Coverage included all nine fitted model checks and independent calibrated probability comparisons, both full-coverage archives, eight scenarios, invalid inputs, artifact failures after a cache hit, exact 60-minute alignment, all original grid geometries and ward overlaps, saved metrics and all supported prediction states. |
| `python -B -m flood.phase1 verify` | Passed. Checks included the 17 prepared outputs plus source hashes, 2,080 cells, 846 rainfall intervals, nine usable proxy overpasses and the zero exact one-hour verified samples finding. |
| Fresh Python 3.12 and Node.js 22 environments | `pip install -r requirements.txt`, `pip check`, fitted-model preflight and `npm.cmd ci` passed in clean temporary environments. The project production build passed strict TypeScript checking. |
| `run-local.ps1 -CheckOnly` and launcher over loopback | All nine fitted models passed preflight. The launcher served the homepage, built assets and reports on a free port. The occupied-port check suggested `-Port`. Historical Replay and the 2/8/31 mm scenario each returned 1,798 estimates and 282 unavailable cells. Current Rainfall returned HTTP 503. |
| `python -B -m flood.phase2.inference` | The documented PERSIANN replay and 2/8/31 mm CLI example each scored 1,798 of 2,080 cells with the default model and a 60-minute horizon. |
| Default archived issue | 18 July 2021 at 03:30 IST → 04:30 IST. Random Forest C classified 1,601 cells positive at its saved threshold. |
| Custom example | 23 August 2025 at 05:33:11 IST → 06:33:11 IST. Random Forest C classified 1,656 cells positive at its saved threshold. |

### Browser verification

Chromium checks passed across all six pages, with desktop viewports of 1920 × 1080, 1440 × 900 and 1366 × 768, an 820 × 1180 layout and a 390 × 844 mobile touch context. The smoke checks exercised map panning, zoom, fit, expanded view, search and selection, layer opacity and toggle controls, both rainfall archive selections, custom scenarios and warnings, algorithm and feature selectors, risk and result filters, date and issue selections, performance details, observation overlays and mobile navigation. The map retained its Canvas element during model changes. The street tile check returned HTTP 200 and displayed OpenStreetMap attribution. A separate run with street requests blocked verified the local fallback and its EC JRC/Google credit. Fourteen screenshots were captured and visually inspected. [JRC attribution](https://global-surface-water.appspot.com/download)

| Final captures | Desktop | Mobile |
| --- | --- | --- |
| Overview | [1440 × 900](phase4-screenshots/desktop-map.png) · [1920 × 1080](phase4-screenshots/desktop-map-1920x1080.png) · [1366 × 768](phase4-screenshots/desktop-map-1366x768.png) | [Overview](phase4-screenshots/mobile-map.png) |
| Forecast | [Forecast](phase4-screenshots/desktop-forecast.png) | [Forecast](phase4-screenshots/mobile-forecast.png) |
| Historical Events | [Historical Events](phase4-screenshots/desktop-history.png) | [Historical Events](phase4-screenshots/mobile-history.png) |
| Model Analysis | [Model Analysis](phase4-screenshots/desktop-analysis.png) | [Model Analysis](phase4-screenshots/mobile-analysis.png) |
| Data Explorer | [Data Explorer](phase4-screenshots/desktop-layers.png) | [Data Explorer](phase4-screenshots/mobile-layers.png) |
| Project Information | [Project Information](phase4-screenshots/desktop-project.png) | [Project Information](phase4-screenshots/mobile-project.png) |

## Setup, cleanup and project structure

The implementation entry points are [`run-local.ps1`](../run-local.ps1), [`flood/preflight.py`](../flood/preflight.py), [`flood/api.py`](../flood/api.py), [`flood/application.py`](../flood/application.py), [`flood/phase2/features.py`](../flood/phase2/features.py), [`flood/phase2/inference.py`](../flood/phase2/inference.py), [`web/main.ts`](../web/main.ts), [`web/map.ts`](../web/map.ts) and [`tests/browser_smoke.py`](../tests/browser_smoke.py). Data, models, offline training and retained research reports stay in their existing directories. Cleanup removed 50 files and the legacy threshold screen. All dependencies with verified runtime or offline uses were retained. [Structure and API](../README.md#repository-and-api) · [Cleanup report](cleanup_report.md)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci
npm.cmd run build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run-local.ps1
```

Use the setup commands once for a fresh environment and the launcher on subsequent runs. The default URL is [Mumbai Flood Lab](http://127.0.0.1:8000/). [Demonstration and viva guide](demo_guide.md)

The application is ready for local academic demonstration using its supplied datasets and fitted artifacts. The label is simulation-defined, true one-hour field accuracy remains unverified, the OPERA proxy agreement was weak, native rain fields are coarse and some rainfall or spatial inputs remain unavailable. Current-time predictions depend on a future compatible feed. The retained results are suitable for explaining the project and its limits in a viva. [Research limitations](ml_methodology.md#runtime-and-limitations)
