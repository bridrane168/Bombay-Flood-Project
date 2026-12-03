# Phase 2 · Mumbai one-hour flood nowcasting research

The application estimates the probability that ordinarily dry land in a Mumbai grid cell meets a simulated shallow-ponding criterion **at issue time + 60 minutes**. This state target includes new and persistent ponding at the target instant. The dataset separately records ponding at issue time so later work can distinguish persistence from a change in state. A dry issue time followed by a wet target does not establish exactly when ponding started. Phase 1 verified **zero** real observations satisfying the exact one-hour flood forecasting contract. The simulation and retrospective OPERA comparisons do not change that result.

## Generated dataset and numerical checks

The build retained 1,798 of 2,080 prediction cells. Of the remaining 282, 274 had insufficient ordinarily dry land, seven lacked a required static feature, and one had insufficient DEM coverage. The domain routed flow over 50,008 90 m blocks. The materialized archives yielded 475 complete native-field IMERG hours and 69 complete PERSIANN hours, including intervals that were too short or too fragmented to use as training scenarios.

The run used **38 historical rainfall sequences from 22 storm groups** and 140 rainfall–parameter combinations. The archive contributed no artificial rainfall. The model labels are simulated. The final source peak was 40.62 mm/h among all complete training scenarios and 32.02 mm/h within the held-out storms. The observed archive spans dry periods and strong regional rainfall, with limited extreme-rate examples at native resolution.

| Partition | Independent event groups | Cell-time rows | Positive | Negative |
| --- | ---: | ---: | ---: | ---: |
| Fit | 12 | 981,708 | 558,211 | 423,497 |
| Tune | 2 | 53,940 | 21,846 | 32,094 |
| Calibrate | 2 | 43,152 | 17,256 | 25,896 |
| Final test | 6 | 656,270 | 353,201 | 303,069 |
| Total | 22 | 1,735,070 | 950,514 | 784,556 |

Among positive target rows, 39,085 had a dry issue-time state and 911,429 were already positive at issue. The row count reflects repeated cells, rainfall pixels, issue times and parameter vectors. The effective number of independent units is much smaller.

Across 140 runs, the largest absolute event mass residual was 5.82 × 10⁻⁷ m³ and the largest step residual was 1.92 × 10⁻⁷ m³. The minimum recorded storage was zero. In the strongest forcing sequence, the reference run peaked at 1,689, 1,480 and 1,138 flooded cells at 1, 2 and 5 cm. At 2 cm, the half-step run peaked at 1,477 cells. The two timesteps agreed on 99.69% of cell-hours and had a positive IoU of 0.994. The mean routing-depth difference was 1.07 mm and the 95th percentile was 0.73 mm. The largest local difference was 4.05 m, so the depth values are unsuitable for engineering water-level estimates. Infiltration and effective drain capacity produced the largest changes in cumulative positive cell-hours in this sensitivity run.

## Data and provenance

| Input | Use and support |
| --- | --- |
| Phase 1 2,080-cell Mumbai municipal grid | Common prediction geography. Ward polygons clip nominal 500 m UTM cells. The normalized geometry, water masks and source inventory are reused. |
| NASA IMERG Final V07 | Original 30-minute NASA source intervals and the bounded NOAA AOML mirror at 0.1°. Two consecutive valid intervals form one UTC hourly depth. Existing measured values take precedence on overlaps. The mirror's declared fill value can hide zero readings, so missing pixels and intervals remain missing. Ten additional two-day source windows across 2024 and 2025 are cached with receipts. [NASA](https://gpm.nasa.gov/data/imerg) · [NOAA mirror](https://erddap.aoml.noaa.gov/hdb/erddap/griddap/precipitation_2024_v07.html) |
| UCI PERSIANN-CCS hourly | 0.04° fields and Phase 1's native mapping. Nine newly cached granules extend forcing to each exact OPERA observation time. Original download dates and hashes accompany the raw granules. [UCI archive](https://persiann.eng.uci.edu/CHRSdata/PERSIANN-CCS/hrly/) |
| Copernicus DEM GLO-30 | Bilinear projection to the 30 m analysis lattice. Mean elevation of modeled dry-land pixels provides the 90 m bed elevation. The existing elevation, slope, local relief and relative elevation supply model predictors. The source is a digital surface model with structures and vegetation. [Copernicus product handbook](https://dataspace.copernicus.eu/sites/default/files/media/files/2024-06/geo1988-copernicusdem-spe-002_producthandbook_i5.0.pdf) |
| BMC drains and manholes | Recomputed clipped line density and nearest drain distance using records marked `Existing`. Manhole density comes from the Phase 1 processing. Registration and design data do not establish historical operating condition or discharge. |
| ESA WorldCover 2021 and JRC seasonality | Phase 1's 30 m masks exclude seasonal and permanent water, wetlands, mangroves and unknown cover from the modeled land. WorldCover built-up fraction serves as a land-cover predictor and a proxy for imperviousness in the simulator. Maps have fixed vintages and classification errors. [ESA product manual](https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/docs/WorldCover_PUM_V2.0.pdf) · [JRC methodology](https://publications.jrc.ec.europa.eu/repository/handle/JRC101267) |
| NASA OPERA DSWx-S1 and historical incident reports | Nine eligible retrospective radar overpasses. Phase 1's cell masks, known detections, eligible non-detections and excluded observations are retained. Copernicus GFM and the BMC register remain available as contextual evidence. Date-only waterlogging reports lack the timing and wet/dry coverage for a cell-level one-hour comparison. [NASA PO.DAAC](https://podaac.jpl.nasa.gov/dataset/OPERA_L3_DSWX-S1_V1) |
| NOAA GFS and BMC pilot | GFS receipts and BMC gauge snapshots are preserved in the existing project. Phase 1 found insufficient paired, timely inputs to train a consistent forecast-rain or live-gauge feature. The Phase 2 models use rainfall history only. GFS remains regional weather context. [NOAA GFS](https://www.ncei.noaa.gov/products/weather-climate-models/global-forecast) |

Rainfall values represent native pixels shared across multiple prediction cells. The simulator distributes each prediction cell's rate over its modeled land and area-weights rates crossing 90 m routing blocks. Acquisition requests use bounded subsets or individual hourly files and verify receipts before downloading again. Phase 2 writes separate directories, and the Phase 1 checksums and proxy tables are retained.

The BMC drain inventory contains end-node IDs, listed widths and heights, inverts and shapes. An auditable hydraulic model also needs reconciled topology, inlet and outlet connectivity, design units and vertical datum, condition, pump and boundary data, and discharge or water levels for calibration. The present sources support a conceptual surface water balance. EPA SWMM's subcatchment storage and Manning flux informed this design. [EPA SWMM manuals](https://www.epa.gov/water-research/storm-water-management-model-swmm)

ISRIC SoilGrids provides mapped soil texture and other modeled properties. The retained inputs lack Mumbai-specific infiltration measurements or an urban fill model, so the soil terms are uncertain. INCOIS documents the Mumbai tide gauge. The workspace has no quality-controlled, datum-aligned water-level series matched to the simulated times and drainage outfalls. No tide series or drainage discharge measurements were invented. Additional original OPERA bands are subject to the collection's Earthdata access requirements. [ISRIC SoilGrids](https://isric.org/explore/soilgrids/) · [INCOIS tide observations](https://www.incois.gov.in/site/dataholdings.jsp) · [IMD historical observations](https://dsp.imdpune.gov.in/index.php)

## Offline simulation

Each 90 m control volume aggregates up to nine eligible 30 m pixels and has a land area A in m², a bed elevation z in m, a surface depth h in m and a soil store s in metres of water equivalent. The solver treats hourly rainfall as a constant rate within each interval. It applies rain, soil drainage, infiltration and storm-drain capture, then updates surface fluxes across all faces concurrently. The same amount leaves one block and enters its neighbor. The mass ledger tracks both stores, rainfall, deep percolation, storm-drain capture and boundary outflow.

- **Soil and infiltration.** Let b be the local built fraction and dt the step in seconds. The effective store is `Smax = C × (1 − b)`. Deep percolation removes `s × [1 − exp(−dt / 14400)]`. Infiltration fills remaining soil storage, limited by surface water and `fmax × (1 − b) × (1 − s/Smax) × dt`. Units are metres after conversion.
- **Storm-water discharge.** Available water bounds the captured depth, `D × [1 − exp(−density / 4)] × [1 − exp(−h / 0.005)] × dt`. Density is the mapped existing drain length per area in km/km² and D is the removal cap in m/s. Captured water leaves the modeled surface. The model has no explicit sewer conveyance or overflow.
- **Surface flow.** Mobile depth is `d = max(h − depression_depth, 0)`. Across a face the higher head supplies flow `Q = (w/n) × d^(5/3) × sqrt(abs(head_i − head_j)/L)` in m³/s. Head equals z + h, separation L is 90 m, and the face width w is scaled by the smaller land fraction of the two neighboring blocks. Manning roughness n is blended using built fraction. The solver limits simultaneous exports to half the donor's mobile volume per step. The timestep experiment uses 60 seconds and 120 seconds.
- **Initial and boundary conditions.** Surface storage starts empty in each contiguous archive run. Starting soil saturation varies by ensemble. Outputs begin after four hours of forcing for training. Municipal edges and edges adjoining unsupported land are closed. Faces adjacent to water-only routing blocks with sufficient mapped permanent-water pixels have one-way free discharge, scaled by the configured outlet fraction and a local DEM reference stage. Real tide, waves, backflow, rainfall outside the municipal domain and sewer transport are outside this scheme.
- **Labels.** At each target instant, a cell is positive when surface depth is at least **2 cm** on **5% of its eligible routed land pixels**, including a minimum of 20 modeled 30 m pixels for eligibility. This defines shallow, spatially material modeled ponding for research. It is neither a field-observed inundation threshold nor a traffic hazard standard. The sensitivity report also evaluates 1 and 5 cm. No simulation state or threshold is used to calculate runtime flood probabilities.

The loss and storage terms are applied in water-depth units before multiplying by the local land area. The explicit solver rejects relative event mass imbalance above 10⁻⁹ and surface or soil depth below −10⁻¹² m. The ledger records the largest absolute step residual, absolute event residual and minimum pre-audit storage.

| Parameter | Ensemble range or fixed value | Basis |
| --- | --- | --- |
| Pervious saturated infiltration rate | 3–16 mm/h | Literature-informed exploratory bounds, consistent with representative SWMM soil hydraulic rates. Unmeasured local infiltration varies substantially. |
| Pervious dynamic storage capacity and initial fraction | 18–45 mm and 0.20–0.75 | Assumed effective shallow store and moisture states. Four-hour warm-up and observed rainfall determine subsequent state. |
| Soil percolation timescale | 4 hours | Assumed response scale for this shallow store. |
| Manning overland roughness | 0.015 for built-up cover, 0.05–0.13 for pervious cover | Literature-informed brackets spanning smooth impervious and vegetated surfaces. [EPA Hydrology reference, chapter 3](https://nepis.epa.gov/Exe/ZyPURL.cgi?Dockey=P100NYRA.txt) |
| Depression storage | 1.5–4 mm | Literature-informed small surface storage range. A single effective depth is assigned to each parameter vector. |
| Effective storm-drain bound and density e-fold | 3–14 mm/h and 4 km/km² | Assumed upper-bound surface removal and geometric capture proxy. The range encompasses differences in inlet access and blockage. |
| Permanent-water boundary outflow factor | 0.35–1 | Assumed range for outlet restriction. The fixed DEM reference supplies a gravity gradient and no water-level forcing. |

The seven named parameter vectors in [hydrology.py](../flood/phase2/hydrology.py) include five development candidates and two unseen combinations. Parameters are scenario assumptions, with selection informed by the exploratory proxy. Values are neither calibrated point estimates for Mumbai's drains nor measured local soil or hydraulic values.

## Calibration and evaluation protocol

The four June 12, June 24, July 6 and July 18, 2025 OPERA overpasses are hydrological calibration passes. The regular forcing runs through the exact earliest sensing timestamp. The simulation footprint is aggregated only over valid, non-conflicting OPERA pixels on Phase 1's ordinarily dry land mask. The comparison preserves eligible zero detections as negatives and excludes unknown, masked, insufficient-coverage and ambiguous detections. Fixed parameter vectors are ranked by mean per-pass average precision of the simulated footprint, with F1 as tie-break and the nominal reference retained for diversity. Thresholds and parameter-selection criteria precede the five later OPERA evaluations.

The retained vectors were P3, P1 and nominal P0. Their mean calibration average precisions were 0.1031, 0.1023 and 0.0945. On the five untouched overpasses the simulator averaged 0.0899, 0.0932 and 0.0900, respectively, against a mean positive proxy rate of 0.0903. These values indicate weak spatial agreement. All simulation footprints and ML outputs should be interpreted in light of that result.

Historical training scenes use complete native rainfall fields and contiguous windows of six hours or longer. The last completed hourly interval at the UTC cutoff supplies the newest predictor. No archive gaps are filled. Overlapping or near rainfall windows from either product share a parent storm group within a 72-hour gap. Four chronological partitions support classifier fitting, hyperparameter tuning, Platt calibration and threshold selection, and final testing. Historical rainfall drives future simulation states, but measured rainfall after issue time, future simulation depths, identifier fields and uncertain hydraulic parameters are excluded from the predictor columns. The entire final partition also runs two unseen hydrological parameter vectors. A separate buffered 4 km row-band experiment refits the selected algorithm outside the held-out band for a spatial and temporal comparison. The final model selection uses mean parent-event average precision on tuning and development Brier score as tie-break.

The three nested feature allowlists use identical rows and partitions.

| Configuration | Feature columns |
| --- | --- |
| A · Rainfall | `rain_60m_mm`, `rain_180m_mm`, `rain_peak_3h_mm_per_h`, `rain_change_60m_mm` |
| B · Rainfall and terrain | A plus `elevation_m`, `slope_deg`, `relief_m`, `relative_elevation_m` |
| C · Rainfall, terrain, drainage and land cover | B plus `drain_distance_m`, `drain_density_km_km2`, `manholes_per_km2`, `worldcover_built_fraction_2021` |

Classifier fitting uses reproducible training sampling capped at 125,000 rows and balanced sample weights. Median imputation lives inside each fitted pipeline, and logistic regression includes training-only scaling. All primary comparisons and runtime scoring require a common complete feature sample. Platt scaling fits a sigmoid on raw logits in a subsequent development partition. That partition also sets the classification threshold by F1. A training prevalence baseline and a one-feature last-hour-rain logistic baseline evaluate whether models improve on simple alternatives. Test reports include precision, recall, F1, balanced accuracy, average precision, ROC-AUC, Brier score, confusion matrices, IoU, and false-positive and false-negative rates. Model-specific explanations include logistic coefficients, tree importances and common held-out permutation drops in average precision. Correlated rainfall and terrain features and the simulator's use of the same geography limit physical interpretation.

The five reserved OPERA passes compare actual ML outputs from an issue time exactly 60 minutes before each sensing start. Radar proxies retain their real observation masks. Model-ineligible cells are also excluded from metrics. Historical rainfall delivery timestamps remain unknown. This is a retrospective proxy agreement assessment. Simulation test scores, OPERA agreement and verified urban forecast accuracy are three distinct measures.

## Held-out simulated results

All nine fitted pipelines used the same 656,270 test rows from six storm groups. The [full evaluation](../data/processed/phase2/evaluation.json) includes confusion matrices, IoU, error rates, reliability bins and scores by parent event, rainfall source, rate band and parameter vector.

| Algorithm | Features | Precision | Recall | F1 | Balanced accuracy | Average precision | ROC-AUC | Brier |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Logistic regression | A | 0.704 | 0.849 | 0.770 | 0.717 | 0.805 | 0.811 | 0.189 |
| Logistic regression | B | 0.748 | 0.902 | 0.818 | 0.774 | 0.864 | 0.863 | 0.157 |
| Logistic regression | C | 0.797 | 0.835 | 0.815 | 0.793 | 0.872 | 0.872 | 0.151 |
| Random forest | A | 0.666 | 0.941 | 0.780 | 0.695 | 0.799 | 0.804 | 0.179 |
| Random forest | B | 0.784 | 0.916 | 0.845 | 0.811 | 0.921 | 0.909 | 0.123 |
| **Random forest** | **C** | **0.817** | **0.900** | **0.856** | **0.832** | **0.940** | **0.929** | **0.111** |
| XGBoost | A | 0.669 | 0.940 | 0.782 | 0.699 | 0.796 | 0.802 | 0.182 |
| XGBoost | B | 0.784 | 0.921 | 0.847 | 0.813 | 0.925 | 0.914 | 0.120 |
| XGBoost | C | 0.814 | 0.910 | 0.859 | 0.834 | 0.942 | 0.931 | 0.108 |

Adding terrain raised average precision for all three algorithms. Adding drainage and land cover together raised it again. Their individual contributions remain unmeasured. The fit-prevalence and last-hour-rain baselines scored 0.538 and 0.791 average precision. The simulated targets also depend on terrain and drainage geography, which limits how far these gains generalize.

The selected model is `random_forest_C` in run `41781531d7f186c27c35`. It uses depth 14, minimum leaf size 12 and threshold 0.47659. Its tuning event-average AP was 0.9596, compared with 0.9593 for XGBoost C. The locked test had 231,898 true negatives, 71,171 false positives, 35,492 false negatives and 317,709 true positives. Its IoU was 0.749, false-positive rate was 0.235 and false-negative rate was 0.100. Scoring the complete held-out simulated test took about 2.1 seconds in the recorded run.

On unseen storms, the model attained average precision of 0.942 with familiar parameter vectors and 0.939 with the two unseen combinations. On the 77,015 matched rows in a buffered 4 km band, average precision was 0.944 using the primary model and 0.905 after refitting outside that band. Hyperparameters came from the primary protocol. The August storm accounted for 512,430 test rows. The model reached average precision of 0.950 on IMERG and 0.747 on PERSIANN, which have different event mixes. It missed all positive cases in the dry recent-history subset. The highest observed-rate band reached 0.999 average precision on 8,565 correlated rows.

The selected model had raw Brier score 0.110 and calibrated Brier score 0.111, so its fitted Platt scaling slightly worsened that test metric. The [reliability diagrams](../reports/generated/phase2/reliability.png) cover all nine configurations. Permutation importance for Random Forest C ranked slope and three-hour rainfall highest, followed by peak rainfall and relative elevation. The evaluation contains standardized logistic coefficients, tree importances, held-out permutation results and XGBoost TreeSHAP contributions checked against fitted margins.

## Held-out satellite results

| OPERA overpass | Matched cell predictions | Proxy positives | Average precision | F1 |
| --- | ---: | ---: | ---: | ---: |
| 30 Jul 2025 · S1A-60306 | 1,535 | 148 | 0.074 | 0.132 |
| 23 Aug 2025 · S1A-60656 | 1,541 | 153 | 0.091 | 0.000 |
| 4 Sep 2025 · S1A-60831 | 1,557 | 147 | 0.093 | 0.000 |
| 16 Sep 2025 · S1A-61006 | 1,532 | 130 | 0.078 | 0.000 |
| 28 Sep 2025 · S1A-61181 | 1,536 | 115 | 0.064 | 0.120 |
| **Pooled** | **7,701** | **693** | **0.080** | **0.103** |

Pooled OPERA proxy ROC-AUC was 0.451, Brier score 0.194, precision 0.074 and recall 0.166. Average precision fell below the 0.090 positive-rate baseline. The frozen threshold predicted zero positives in three passes. Thirty otherwise eligible OPERA observations lacked model coverage. The evidence shows weak transfer to temporary-water observations and does not support operational flood warning use. The [30 July map](../reports/generated/phase2/S1A-60306.png) shows the spatial comparison. Each pass has a rendered map and a GeoJSON export.

## Runtime and Phase 3

`flood.phase2.inference` loads a checksum-verified fitted preprocessing and classifier pipeline, invokes its probability interface and applies the fitted probability calibration and saved decision threshold. Flask calls this engine for historical replay and explicitly hypothetical user-supplied rainfall. The simulator runs offline only. Unsupported cells return status without probabilities, and missing, corrupt or incompatible artifacts make predictions unavailable. Each result includes its grid ID, issue and target timestamps, 60-minute horizon, rainfall source and freshness, model ID, feature configuration, and simulation target provenance. The old synthetic shading and rainfall-trigger screening are absent from the forecast interface. The legacy research fixtures and weather screen retain their own endpoints for historical compatibility.

On 30 July 2025, the historical replay issued at 05:33:11 IST and predicted for 06:33:11 IST. It scored 1,798 cells and classified 967 as positive. A separate hypothetical 2, 8 and 31 mm rainfall sequence scored the same eligible cells and classified 1,656 as positive. Both counts came from the production inference engine calling fitted model artifacts. The [selected fitted model](../models/phase2/41781531d7f186c27c35/random_forest_C.joblib), [checksummed model manifest](../models/phase2/41781531d7f186c27c35/manifest.json) and [historical replay export](../reports/generated/phase2/historical_inference.json) identify the run.

An authorized runtime rain adapter would need to deliver three complete contiguous hourly fields by issue time, with measurement intervals, native grid, publication, actual receipt and quality flags. NASA reports typical latency around four hours even for IMERG Early, and Final is a retrospective product. BMC gauge coverage, original receipt tracking, product bias and target alignment need prospective evaluation. NOAA GFS could support a future experiment with archived issue-time cycles. The local app returns forecast-unavailable for live requests. Phase 4 retired the legacy weather screening endpoint. [NASA IMERG product latency](https://gpm.nasa.gov/data/imerg)

## Verification

All 41 automated tests passed with the generated artifacts in place. They cover the 60-minute target, parent-event isolation, past-only features, geographic eligibility, duplicate and gap handling, model switching, probability equality with loaded classifier and calibrator outputs, failures on missing or corrupt artifacts, stale rainfall, and the absence of simulator imports at inference. All nine model artifacts loaded and passed their checksum checks. The CLI scored 1,798 cells in both archive and hypothetical modes, and the Flask endpoint returned HTTP 503 for live inputs. The production frontend build and desktop/mobile Chromium smoke checks passed. The Phase 1 verification reran against all 17 checksummed outputs.

## Reproduction

Run from the project root in PowerShell. Acquisition is cache-aware and optional when its inputs are present.

```powershell
$py = ".venv/Scripts/python.exe"
& $py -m pip install -r requirements.txt
& $py -m flood.phase1 verify
& $py -m flood.phase2.acquire
$env:OPENBLAS_NUM_THREADS = "1"
& $py -m flood.phase2 prepare
& $py -m flood.phase2 scenarios
& $py -m flood.phase2 simulate
& $py -m flood.phase2 train
& $py -m flood.phase2 evaluate
& $py -m flood.phase2.inference --issue 2025-08-23T00:03:11Z --source UCI_CHRS_PERSIANN_CCS_HOURLY
& $py -m flood.phase2.inference --issue 2025-08-23T00:03:11Z --depths 2 8 31
& $py -m unittest discover -s tests -v
npm run build
```

The `all` stage combines preparation, simulation, training and evaluation. To run Flask and the compiled map, use the existing [local run instructions](../README.md#run-locally).

## Generated files

| Path | Contents |
| --- | --- |
| `data/raw/phase2/` | Ten additional NOAA subsets, nine PERSIANN granules and file-specific receipts and hashes |
| `data/processed/phase2/inputs.json` | Source hashes, checked prepared assets and the geographical coverage summary |
| `data/processed/phase2/geography.parquet` and `*_hourly.parquet` | Runtime geography, eligibility and prepared native rainfall depths |
| `data/processed/phase2/training.parquet`, `scenarios.parquet` | Actual future labels, approved features, scenario source, parent storms and parameter runs |
| `data/processed/phase2/dataset_provenance.json`, `leakage_report.json` | Schema, class counts, independent storm counts and validation |
| `data/processed/phase2/simulation_calibration.json`, `simulation_satellite_held_out.json` | Offline simulator calibration and untouched observation comparison |
| `data/processed/phase2/mass_balance.json`, `sensitivity.json` | Water audit per scenario and parameter vector, alternate thresholds, standard and half step, and parameter sensitivity |
| `data/processed/phase2/evaluation.json`, `held_out_predictions.parquet` | All nine configurations, baselines, interpretation and matched sample-level scores |
| `data/processed/phase2/satellite_comparison.json`, `held_out_satellite_predictions.parquet` | Retrospective proxy metrics with model predictions, masks and statuses |
| `models/phase2/active.json`, `models/phase2/<run>/` | Selected run and checksummed fitted pipelines for all nine configurations |
| `reports/generated/phase2/` | Reliability diagram, five side-by-side maps and GeoJSON, and batch inference exports |
