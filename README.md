# Mumbai Flood Lab

Mumbai Flood Lab is a simulation-trained machine learning research prototype for one-hour, grid-level urban ponding estimation. It calculates calibrated probabilities and binary classifications from fitted models across Mumbai's existing nominal 500 m study grid. All 2,080 cells remain visible. With complete rainfall, 1,798 cells can be scored and 282 display their exclusion reason.

## What the application does

- **Overview and Forecast** show the Mumbai map, available predictions, risk display bands and the forecast table. Inspect a cell for issue and target time, rainfall, terrain, drainage, land cover, model provenance and available historical evidence.
- **Historical Replay** loads archived NASA IMERG Final or UCI PERSIANN rainfall. The default demonstration is the 18 July 2021, 03:30 IST IMERG issue, with a target of 04:30 IST and Random Forest C.
- **Custom Rainfall Scenario** accepts three hourly depths in millimetres, oldest first. The same fitted model runs using the hypothetical inputs and warns when an engineered rainfall feature falls outside the recorded training corpus.
- **Current Rainfall** displays compatibility and freshness. Current estimates are unavailable until a compatible timely feed can deliver the three needed observation hours.
- **Historical Events, Model Analysis and Data Explorer** show dated reports and satellite evidence, saved held-out scores and feature importance, and available geographic layers and dataset provenance.

The application uses Python, Flask, pandas, NumPy, GeoPandas, Shapely, PyProj, Rasterio and Parquet/GeoParquet. Models use scikit-learn and XGBoost, stored with joblib. The frontend uses TypeScript, Vite, CSS and Leaflet Canvas. Playwright checks the production frontend in Chromium.

## Installation

The tested Windows environment uses Python 3.12 and Node.js 22. Run these setup commands from the project folder in PowerShell. Retain the supplied paths under `data/`, `models/` and the original source directories. [Acquisition and recovery](docs/acquisition.md)

```powershell
py -3.12 -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.txt
npm.cmd ci
npm.cmd run build
```

The first installation needs the package registries. The fitted artifacts use the pinned scikit-learn and XGBoost versions in `requirements.txt`. `.env.example` shows optional build-time basemap settings. No weather credentials are needed for Historical Replay or Custom Rainfall Scenario.

## Run locally

Double-click `Start Mumbai Flood Lab.cmd` in File Explorer. It uses port 18765 and opens your default browser once Flask responds. Keep the launcher window open while using the dashboard.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run-local.ps1
```

Keep the launcher open and go to [Mumbai Flood Lab](http://127.0.0.1:8000/). Use `-Port 8765` if port 8000 is occupied. Add `-CheckOnly` to check the prepared files, frontend build and nine fitted artifacts without starting Flask. Normal startup uses the supplied artifacts. Use `npm.cmd run dev` in another terminal for frontend development with Flask on port 8000. Run `npm.cmd run build` after frontend edits to refresh the build Flask serves.

## Dataset inventory

| Source and provenance | Spatial and temporal support | Use |
| --- | --- | --- |
| BMC municipal wards, real vector geometry | Nominal 500 m UTM grid clipped by supplied wards, static | Prediction grid and ward assignment |
| NASA GPM IMERG Final V07, real satellite rainfall | 0.1°, 30 minutes aggregated to hours | Archived forcing, fit features and replay |
| UCI PERSIANN-CCS, real satellite rainfall | 0.04°, selected hourly archive windows | Archived forcing, fit features and replay |
| Copernicus DEM GLO-30, real surface model | Nominal 30 m, static | Elevation, relief, slope and offline routing |
| BMC storm-water drainage, real inventory | Vector lines and manhole points, static snapshot | Drainage predictors and overlays |
| ESA WorldCover 2021 and JRC Global Surface Water 2024, real derived maps | 10 m native WorldCover and 30 m JRC, evaluated on a 30 m lattice | Built-up fraction and ordinarily dry land mask |
| BMC reports and register, real contextual evidence | Approximate sites, dated reports and static register | Locations, report context and map inspection |
| NASA OPERA DSWx-S1 and Copernicus EMS GFM, real radar-derived products | 30 m OPERA and 20 m GFM, selected 2025 overpasses | Contextual layers and separate OPERA proxy comparison |
| BMC pilot gauges and NOAA GFS, real provider products | 15-minute station observations and 0.25° regional hourly forecast | Provider freshness and context |
| Phase 2 physics-informed ponding, simulated targets | 90 m routing aggregated to grid cell, hourly | Binary ponding at issue +60 minutes |

The machine-readable catalog includes local availability and dataset sources. [Application dataset catalog](data/phase3-datasets.json) · [Detailed inventory](docs/data-inventory.md)

## Methodology and evaluation

Offline, real rain and geography drive a surface-water balance. A positive training target is simulated depth of at least 2 cm over at least 5% of eligible modeled land at issue +60 minutes. The dataset contains 1,735,070 rows across 38 archived rainfall sequences, 22 storm groups and 140 rainfall–parameter runs. Chronological parent-storm partitions separate fitting, tuning, calibration and final evaluation.

Logistic Regression, Random Forest and XGBoost each use A for rainfall, B for rainfall plus terrain, or C for rainfall, terrain, drainage and built-up land cover. Runtime joins relevant prepared rows, calls fitted preprocessing and classifier inference, applies saved calibration and compares the probability with the saved classification threshold. Flask sends the resulting probability, class, time, status and provenance to the frontend. [Methodology and all nine results](docs/ml_methodology.md) · [Architecture](docs/architecture.md)

Random Forest C was selected using the tuning storms. On 656,270 held-out **simulated** targets it achieved precision 0.8170, recall 0.8995, F1 0.8563, AP 0.9404, ROC-AUC 0.9286, balanced accuracy 0.8323, Brier 0.1109 and IoU 0.7487. Its saved threshold is 0.4765891592. The separate OPERA radar comparison had pooled AP 0.0804 on 7,701 matches and showed weak proxy agreement. [Saved evaluation](data/processed/phase2/evaluation.json) · [OPERA comparison](docs/phase2.md#held-out-satellite-results)

## Repository and API

| Location | Purpose |
| --- | --- |
| `web/`, `dist/` | Frontend source and generated Vite release build |
| `flood/api.py`, `flood/application.py`, `flood/preflight.py` | Flask routes, application data assembly, local setup checks |
| `flood/acquire.py`, `flood/phase1*.py`, `flood/process.py` | Source acquisition, geographic processing and observation contracts |
| `flood/phase2/` | Shared rainfall features, offline simulation, training, evaluation and fitted inference |
| `data/raw/`, `data/processed/` | Preserved source downloads, receipts, datasets and derived outputs |
| `models/phase2/` | Active pointer, model manifest and all nine fitted artifacts |
| `tests/`, `docs/`, `reports/generated/` | Automated checks, project documentation and retained research exports |

The Flask API includes `GET /api/predictions/options`, `GET /api/predictions`, `/api/rainfall/{history,current}`, `/api/layers/{grid,wards,drains,manholes}`, `/api/history/{events,cells}`, `/api/performance/phase2`, `/api/datasets` and `/api/system`. Here is a fitted example. [Full route and response reference](docs/api.md)

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/predictions?mode=scenario&issue=2025-08-23T00:03:11Z&rain_mm=2,8,31'
```

## Testing and reproduction

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -B -m pip check
& $py -B -m unittest discover -s tests -v
& $py -B -m flood.phase1 verify
npm.cmd run build
& $py -m pip install playwright==1.65.2
& $py -m playwright install chromium
& $py -B tests/browser_smoke.py --screenshots docs/phase4-screenshots
```

The browser script starts its own loopback server. Use `--browser-executable` with an installed Chrome or Edge path to reuse that browser. The Phase 1 verifier checks 17 saved dataset hashes. For archival processing and full offline model reproduction, follow the exact data prerequisites and staged commands in the [Phase 1 build steps](docs/phase1.md#output-files-and-regeneration) and [Phase 2 build steps](docs/phase2.md#reproduction). To rebuild the Phase 2 dataset, fit all nine models and regenerate evaluation, use `& $py -m flood.phase2 all` with the prepared Phase 1 inputs. Use `& $py web/export_context.py` to refresh the browser's derived charts and water outline before rebuilding. Offline reproduction rewrites research outputs and can take substantially longer than starting the app.

## Limitations

The model estimates a simulated ponding target. Independent exact one-hour wet/dry verification is unavailable, the separate OPERA comparison showed weak agreement, and the system is a research prototype. Native rainfall is coarse relative to the grid. Some cells lack qualifying terrain or land support, and some archive hours have missing rain. Historical records have incomplete coverage. The current rainfall panel reports provider availability, and the local map can use the bundled water reference when street tiles are unavailable. [Demonstration and viva](docs/demo_guide.md) · [Phase 4 verification](docs/phase4.md) · [Cleanup](docs/cleanup_report.md)
