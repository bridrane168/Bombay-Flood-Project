# Machine learning methodology

Mumbai Flood Lab estimates grid-level shallow ponding exactly **60 minutes after issue time**. A positive label means the offline solver produced at least 2 cm of surface water over at least 5% of eligible modeled land in that cell at the target time. The label includes persistent ponding and ponding that developed after issue time. Phase 1 found zero independently verified cell wet/dry observations that met the exact one-hour contract. The training labels therefore come from simulation driven by observed rainfall and measured or mapped geography. [Phase 1 audit](phase1.md) · [Phase 2 methods](phase2.md)

## Real inputs and offline labels

IMERG Final V07 provides 0.1° half-hour rainfall. Two complete measurements form an hourly depth. The separate PERSIANN-CCS archive gives 0.04° hourly rainfall. Both products retain their native mapping. Copernicus GLO-30 supplies elevation, BMC inventories supply drainage and manholes, and ESA WorldCover supplies a built-up proxy. WorldCover and JRC seasonality support the ordinarily dry land mask. The original nominal 500 m UTM grid is clipped to the Mumbai wards. Of 2,080 cells, 1,798 meet the simulation and static input criteria. [Dataset inventory](data-inventory.md) · [Application dataset catalog](../data/phase3-datasets.json)

The offline solver routes water through 50,008 90 m control volumes derived from eligible 30 m pixels. It accounts for rainfall, depression storage, infiltration, soil percolation, conceptual storm-drain capture, Manning-style surface exchange and outflow. It audits mass conservation, aggregates the ponded footprint to the original grid and records the future binary state. Uncertain infiltration, drain capture, storage and roughness are varied over parameter vectors. The parameters represent a conceptual surface water balance. The simulation omits explicit sewer conveyance and tide coupling. [Hydrology code](../flood/phase2/hydrology.py) · [Simulator diagnostics](phase2.md#offline-simulation)

## Data and features

The saved run used 38 observed rainfall sequences, 22 parent storms, 140 rainfall–parameter runs and 1,735,070 cell-time rows. There are 950,514 positives and 784,556 negatives. Positive rows include 39,085 dry-at-issue cases and 911,429 already-positive cases. The rows repeat storms, shared rainfall pixels, locations and parameter settings. Parent storms are the independent grouping unit used for splitting. [Dataset provenance](../data/processed/phase2/dataset_provenance.json)

| Chronological partition | Storm groups | Rows | Positive | Negative |
| --- | ---: | ---: | ---: | ---: |
| Fit | 12 | 981,708 | 558,211 | 423,497 |
| Tune | 2 | 53,940 | 21,846 | 32,094 |
| Calibrate | 2 | 43,152 | 17,256 | 25,896 |
| Final test | 6 | 656,270 | 353,201 | 303,069 |

| Configuration | Predictor columns |
| --- | --- |
| A | Latest completed hourly rainfall, total and peak over three completed hours, and latest depth minus the preceding depth |
| B | A plus elevation, slope, local relief and relative elevation |
| C | B plus distance to an existing drain, existing drain density, manhole density and WorldCover built-up fraction |

The rainfall window ends at the most recent whole UTC hour. Missing native inputs stay missing. The 60-minute target is measured from the actual issue timestamp, including any minutes and seconds after the rainfall cutoff. Future rainfall, future simulation states, IDs, simulation parameter values and historical evidence are excluded from the predictor allowlists. [Feature contract](../flood/phase2/features.py) · [Leakage checks](../data/processed/phase2/leakage_report.json)

## Fitting, selection and calibration

Logistic Regression fits a linear log-odds model and uses training-only scaling. Random Forest aggregates decision-tree probabilities. XGBoost fits a boosted tree ensemble. All three use a fitted median-imputation step and each is trained on A, B and C. The main geographic and rainfall eligibility checks require finite selected features before inference.

Overlapping or nearby rainfall windows across products share a parent storm within a 72-hour gap. Fitting uses a reproducible sample capped at 125,000 rows with balanced sample weights. The tuning partition ranks hyperparameters and final candidate models by event-macro average precision, with development Brier score breaking candidate ties. The subsequent calibration partition fits Platt scaling on raw classifier log-odds and selects an F1-based classification threshold. The held-out test includes unseen storm groups and two unseen simulation parameter vectors. Random Forest C led tuning with event-macro AP of about 0.9596 and is the selected release model. Its threshold is 0.4765891592. [Training implementation](../flood/phase2/training.py) · [Fitted model manifest](../models/phase2/41781531d7f186c27c35/manifest.json)

## Final simulated-target evaluation

| Fitted model | Precision | Recall | F1 | AP | ROC-AUC | Balanced accuracy | Brier | IoU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Logistic Regression A | .7043 | .8486 | .7698 | .8049 | .8110 | .7167 | .1889 | .6257 |
| Logistic Regression B | .7479 | .9023 | .8179 | .8636 | .8632 | .7740 | .1572 | .6919 |
| Logistic Regression C | .7966 | .8346 | .8151 | .8716 | .8715 | .7931 | .1511 | .6880 |
| Random Forest A | .6656 | .9415 | .7798 | .7993 | .8045 | .6951 | .1788 | .6391 |
| Random Forest B | .7836 | .9163 | .8448 | .9205 | .9095 | .8107 | .1225 | .7313 |
| **Random Forest C** | **.8170** | **.8995** | **.8563** | **.9404** | **.9286** | **.8323** | **.1109** | **.7487** |
| XGBoost A | .6687 | .9403 | .7816 | .7960 | .8022 | .6988 | .1816 | .6415 |
| XGBoost B | .7845 | .9210 | .8473 | .9248 | .9144 | .8131 | .1197 | .7350 |
| XGBoost C | .8138 | .9104 | .8594 | .9419 | .9309 | .8338 | .1084 | .7535 |

The Random Forest C confusion matrix contains 231,898 true negatives, 71,171 false positives, 35,492 false negatives and 317,709 true positives. Model Analysis reads saved metrics, per-model matrices and feature importance. For Random Forest C, held-out permutation importance ranks slope and three-hour rain first. Importance measures reflect association with simulated targets and correlated inputs. The separate five-pass OPERA proxy comparison pooled 7,701 cells, with AP 0.0804, F1 0.1026 and IoU 0.0541. This is weak agreement with temporary surface water in the available radar observations. [Full evaluation artifact](../data/processed/phase2/evaluation.json) · [OPERA comparison](../data/processed/phase2/satellite_comparison.json)

## Runtime and limitations

Flask joins three completed archive hours or a hypothetical three-hour sequence to the prepared geography. It verifies the fitted model against the manifest, computes batch `predict_proba`, applies the fitted calibration and compares the probability with the saved class threshold. The map's display bands start at 0%, 20%, 50% and 75%. They convey the magnitude of model probability separately from the binary classification. Excluded and incomplete cells retain their geometry with unavailable prediction fields. The scenario range message checks the extrema recorded across the saved simulation-training corpus and keeps the submitted features intact. The archives are much coarser than the output grid, timely compatible input is unavailable, report locations are sparse, and field accuracy for a one-hour flood warning remains unverified. [Inference code](../flood/phase2/inference.py) · [API contract](api.md)
