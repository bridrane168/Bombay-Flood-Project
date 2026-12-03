# Mumbai Flood Lab architecture

Flask serves the Vite build and local data on one loopback origin. The original municipal grid links rainfall mappings, environment features, predictions and historical evidence through `cell_id`. Offline hydrological simulation supplies the supervised target. Interactive requests call the fitted inference pipeline.

```mermaid
flowchart LR
    subgraph Offline[Offline data and model build]
        Raw[Real rainfall, wards, DEM, water masks, land cover and drains] --> Prep[Phase 1 and Phase 2 processing]
        Prep --> Grid[Original 2,080-cell grid and static predictors]
        Prep --> Rain[Native hourly rainfall and cell mappings]
        Grid --> Sim[Phase 2 hydrology over 90 m control volumes]
        Rain --> Sim
        Sim --> Labels[Future ponding labels at issue plus 60 minutes]
        Rain --> Features[Shared rainfall feature engineering]
        Grid --> Features
        Features --> Join[Join by issue and cell and group by parent storm]
        Labels --> Join
        Join --> Train[Fit, tune and calibrate nine pipelines]
        Train --> Eval[Held-out simulated evaluation and separate OPERA comparison]
        Train --> Store[Joblib bundles, active pointer and manifest]
    end
    subgraph Runtime[Local runtime]
        UI[TypeScript and Leaflet] --> API[Flask prediction request]
        API --> Inputs[Archived or hypothetical hourly depths and prepared geography]
        Inputs --> Model[Checksum-verified fitted inference]
        Model --> Response[Probability, saved-threshold class, display band and coverage]
        Response --> UI
        API --> Provider[Current rainfall availability]
    end
    Grid --> Inputs
    Rain --> Inputs
    Store --> Model
    Eval --> UI
```

## Data preparation and geography

```mermaid
flowchart TD
    Ward[BMC municipal ward geometry] --> Project[Project to UTM 43N]
    Project --> Clip[Clip original nominal 500 m grid to municipal study area]
    DEM[Copernicus DEM] --> Static[Cell terrain summaries]
    Drain[BMC drains and manholes] --> Static
    Masks[WorldCover and JRC surface water] --> Land[Ordinarily dry modeled land and coverage]
    Clip --> Land
    Clip --> Static
    Land --> Eligibility[Mark eligible cells and retain exclusion reasons]
    Static --> Eligibility
    IMERG[Native half-hour IMERG] --> Hourly[Two valid half-hours per native hourly depth]
    PERSIANN[Native hourly PERSIANN] --> Mapping[Prepare native grids and cell mappings]
    Hourly --> Mapping
    Eligibility --> Geo[GeoParquet retaining all polygon IDs]
    Mapping --> Archives[Hourly Parquet archives and cell-to-pixel tables]
```

`flood/process.py` builds the project grid and infrastructure layers. `flood/phase1.py` builds the analysis data and receipt checks. `flood/phase2/dataset.py` prepares geography and the 90 m routing support. At runtime `flood/application.py` assigns the ward with the largest positive overlap, using a stable ward order for ties, and exports grid shapes as WGS84 GeoJSON. OPERA, GFM and the BMC reports use the shared grid for contextual display.

## Offline simulation and fitted models

```mermaid
flowchart LR
    A[Real contiguous storm rainfall] --> B[90 m surface and soil stores]
    C[Terrain, modeled dry land, built fraction and mapped drainage] --> B
    B --> D[Infiltration, drain capture, routing and mass audit]
    D --> E[Aggregate future ponded area to the 500 m cell]
    E --> F[Binary target at issue plus 60 minutes]
    G[Three completed hours and static features at issue] --> H[Training joins with storm-group isolation]
    F --> H
    H --> I[Logistic Regression, Random Forest and XGBoost on A, B and C]
    I --> J[Development calibration and saved thresholds]
    J --> K[Held-out simulated metrics and importance]
    J --> L[Manifest, active pointer and nine fitted bundles]
    L --> M[Separate retained OPERA comparison]
```

The solver, dataset construction and training are in `flood/phase2/hydrology.py`, `dataset.py` and `training.py`. `assessment.py` produces the separate satellite comparison. The same rainfall definitions in `features.py` serve the offline dataset and runtime.

## Runtime request and visualization

```mermaid
sequenceDiagram
    participant U as Browser with Leaflet
    participant F as Flask API
    participant A as Prepared archives and GeoParquet
    participant M as Fitted model cache
    U->>F: Request options, grid and historical context
    F->>A: Read revision-keyed prepared data
    F-->>U: Replay choices, geometries and evidence
    U->>F: Historical or hypothetical rainfall with issue and model ID
    F->>M: Verify active manifest and artifact compatibility
    alt Complete eligible rows and compatible model
        F->>A: Join the preceding hourly features and geography by ID
        F->>M: Batch predict_proba and fitted calibration
        M-->>F: Calibrated probabilities and saved threshold
        F-->>U: Cell rows, coverage, issue and target, and aggregate counts
        U->>U: Update Canvas styles, result table and inspector by grid ID
    else Missing inputs or unavailable artifact
        F-->>U: Explicit status and unavailable probabilities
    end
```

`flood/api.py` validates requests and returns responses. `flood/application.py` assembles forecasts and caches bounded serialized responses by model, archive, geography, evidence and scenario evaluation revision. `flood/phase2/inference.py` loads the fitted pipeline, validates its feature contract and applies the saved calibration and threshold. `web/forecast.ts`, `web/map.ts` and `web/inspector.ts` render the result. The Leaflet Canvas grid persists during forecast updates. Ward and infrastructure overlays load on demand. The bundled JRC derived water outline provides local orientation when street tiles fail.
