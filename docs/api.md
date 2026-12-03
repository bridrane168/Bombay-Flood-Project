# Local API

Base URL is `http://127.0.0.1:8000/api`. Paths return JSON, except the layers return GeoJSON in EPSG:4326. Supply ISO 8601 timestamps with an explicit offset. Rainfall and verified flood observations use half-hour boundaries. Satellite routes use the exact overpass timestamps returned by `/times`. When manually building a URL, encode a plus offset as `%2B`. The browser presents times in IST.

| Method and path | Response |
| --- | --- |
| `GET /status` | Overall availability, archive freshness, grid and data metadata, model version, and explanatory notes |
| `GET /catalog` | Dataset sources, origin, access terms and observed local coverage |
| `GET /times` | Rainfall interval ends, historical times by verified event, and satellite observation and held-out overpass times |
| `GET /layers/grid` | Original study grid geometry with cell IDs, wards, eligibility and Phase 2 static features |
| `GET /layers/wards` | The 24 supplied Mumbai ward polygons |
| `GET /layers/drains` and `GET /layers/manholes` | Clipped drainage network geometry |
| `GET /rainfall?end=2021-06-23T12:00:00Z` | Retrospective IMERG rate in mm/h by cell, native spatial resolution, data timestamp |
| `GET /historical?event=<id>&observed_at=<timestamp>` | Reviewed flood or dry observations and their evidence |
| `GET /observations` | Mapped register, date-level reports, IMERG, station and archived GFS context, traffic action evidence and descriptive geographic comparisons |
| `GET /weather` | Named, prospectively captured GFS cycle, receipt and next complete provider hour when fresh, with BMC pilot gauge availability |
| `GET /predictions/readiness` | Model training evidence, gauge archive, spatial and timing readiness |
| `GET /satellite/observed?at=2025-09-28T01:03:18Z` | OPERA surface-water fraction and classified-pixel coverage by cell |
| `GET /satellite/masked?at=2025-09-28T01:03:18Z` | Observed OPERA surface-water fraction after excluding JRC historical permanent water |
| `GET /satellite/estimates?at=2025-09-28T01:03:18Z` | Archived held-out model scores and previous available observation dates by cell |
| `GET /satellite/reference/permanent` and `GET /satellite/reference/seasonal` | JRC 2024 covered-pixel fractions for 12 and 1–11 months of water, respectively |
| `GET /satellite/performance` | Chronological splits, test comparisons, coverage rules and artifact digests |
| `GET /predictions/options` | Fitted model metadata and selectable historical sources, dates and issue times with rainfall coverage |
| `GET /predictions?mode=historical&issue=<timestamp>&source=<product>` | Replay using three archived hours ending at or before the supplied issue time |
| `GET /predictions?mode=scenario&issue=<timestamp>&rain_mm=2,8,31` | Run a fitted model with the previous three hourly rainfall depths in mm, oldest first |
| `GET /predictions?mode=current` | Current rainfall availability for model inference. Returns HTTP 503 while compatible observations are unavailable. `mode=live` also selects this mode. |
| `GET /rainfall/current` | Current rainfall source compatibility, observation receipts and freshness |
| `GET /rainfall/history?source=<product>&date=YYYY-MM-DD` | Available archived hourly rainfall summarized over native pixels on the selected IST date |
| `GET /history/events` and `GET /history/cells` | Incident, register and overpass catalog, and contextual evidence by cell |
| `GET /history/satellite/<product>?pass=<id>` | Coverage and observed fractions for one `opera` or `gfm` pass |
| `GET /performance/phase2` | Held-out simulated metrics, fitted feature contracts, thresholds, feature importance and the separate OPERA proxy comparison |
| `GET /datasets` and `GET /system` | Application dataset catalog and system status |
| `GET /performance` and `GET /performance/spatial` | Legacy verified-event research endpoints when eligible |

The forecast target is simulated ponding exactly 60 minutes after an ISO 8601 issue timestamp with a timezone. Historical mode accepts `NASA_GPM_3IMERGHH_V07_FINAL` or `UCI_CHRS_PERSIANN_CCS_HOURLY`. Historical and scenario modes accept optional `model` and `cell_id`. The supported `horizon` is 60. Request a model ID from the options endpoint or omit it to use the selected fitted artifact.

Each prediction row reports its grid ID, geographic coordinates, ward, area, eligibility and geometry reference. It carries the fitted probability, binary classification, risk category, prediction status, issue and target timestamps, model ID, algorithm, feature set, model threshold, rainfall metadata, environment features and historical evidence. The `values` object contains scored cells. Other cells have a status and null prediction fields. The top-level response provides a rainfall-window summary and counts based on the batch. A replay cutoff is the most recent completed UTC hour, and original historical delivery remains unknown.

Scenario results include `scenario_warnings`. A warning identifies features outside the saved rainfall ranges across the simulation-training corpus, including the held-out partitions. The fitted model receives the original feature values. The historical screening route was retired in Phase 4. The weather route still reports its provider context.

Flask also serves `GET /`, `GET /assets/<filename>`, and `GET /documentation/phase1` through `/documentation/phase4`. The application uses hash navigation for its six browser pages.

HTTP 400 identifies malformed requests or unsupported horizons. HTTP 404 identifies a requested unknown time, cell or event/time combination. HTTP 503 identifies a missing fitted artifact or rainfall input. These responses carry a human-readable `detail`.

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/rainfall?end=2021-06-23T12:00:00Z"
Invoke-RestMethod "http://127.0.0.1:8000/api/predictions?mode=historical&issue=2025-08-23T00:03:11Z&source=UCI_CHRS_PERSIANN_CCS_HOURLY"
```

The browser requests the visible OpenStreetMap raster tiles by default. Turn off Street basemap to use the bundled JRC water reference and local study grid. Set `VITE_TILE_URL` and `VITE_TILE_ATTRIBUTION` at build time for another provider. Use the provider's permitted access model and attribution. [OSM tile policy](https://operations.osmfoundation.org/policies/tiles/) · [JRC source attribution](https://global-surface-water.appspot.com/download)
