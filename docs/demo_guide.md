# Demonstration and viva guide

From the project root with the supplied data, dependencies and frontend build in place, run the local launcher and open the printed address. Keep that terminal open through the demonstration. [Installation](../README.md#installation)

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run-local.ps1
```

## Eight-minute demonstration

| Time | What to show |
| --- | --- |
| 0:00–1:00 | Open the Overview at `http://127.0.0.1:8000/`. Explain the objective and point out the 2,080-cell study grid, 1,798 available estimates, Random Forest C and the 60-minute horizon. |
| 1:00–2:00 | Read the initial Historical Replay issue, 18 July 2021 at 03:30 IST, and target, 04:30 IST. Identify NASA IMERG as archived rainfall. The map estimates simulated-target ponding using the fitted model. |
| 2:00–3:00 | Click a colored cell to open its inspector. Show cell ID, clipped area, ward, coordinates, model probability, binary class, the three rainfall intervals and terrain or drainage. Click a gray cell to show its exclusion reason. |
| 3:00–4:00 | In Forecast, select Custom Rainfall Scenario and enter 2, 8 and 31 mm from oldest to latest. Click Run prediction. The rainfall columns represent hypothetical input. The chart, table and class counts show the new fitted result. |
| 4:00–5:00 | Select Logistic Regression and feature set A. Run again with the same rainfall and inspect the result. Switch to Random Forest C to demonstrate the feature and algorithm controls. |
| 5:00–6:00 | In Data Explorer, change grid shading to elevation, then display wards or storm-water drains. Open Historical Events, find Andheri Subway and identify a dated report or OPERA overpass and its source. |
| 6:00–7:00 | Open Model Analysis. Explain F1 and average precision for the held-out simulated targets, then open a model's confusion matrix and importance chart. Point to the separate OPERA comparison and its weak agreement. |
| 7:00–8:00 | Open Project Information. Trace observed forcing and geography through offline label simulation, then fitted runtime inference. Show Current Rainfall availability if time permits. A compatible timely rainfall input is currently unavailable. |

On a mobile display, open **Prediction inputs** to access the controls and use the top-left navigation toggle. The grid and local water outline remain available if street tiles fail. [Final browser screenshots](phase4.md#browser-verification)

## Viva questions

| Question | Answer |
| --- | --- |
| Why develop the project and why Mumbai? | The project tests whether recent rainfall and local geography can support one-hour urban ponding estimates. Mumbai has documented monsoon waterlogging and supplied municipal boundaries, infrastructure and historical evidence for the study. |
| Why a 500 m grid? | It retains the existing ward-clipped analysis unit and makes results easy to join across datasets and inspect. Native rain pixels span multiple cells. |
| Which data did you use? | IMERG and PERSIANN rainfall, BMC wards, drains and manholes, Copernicus DEM, ESA WorldCover and JRC water seasonality. BMC reports, OPERA and GFM provide observation context. |
| Why were simulated labels needed? | The Phase 1 audit found zero eligible independently verified, exactly aligned one-hour cell wet/dry samples. |
| How did you generate labels? | An offline 90 m surface water balance routes real historical rainfall using terrain, built-up fraction and drainage. The label at issue +60 minutes is positive if water reaches 2 cm on at least 5% of eligible modeled land. |
| Is the app rule-based? | Runtime uses fitted model probabilities, stored Platt calibration and a fitted-run classification threshold. The map bands summarize those probabilities. |
| Which algorithms did you use? Why Random Forest? | Logistic Regression, Random Forest and XGBoost each ran with feature sets A, B and C. Random Forest C led the tuning storm-group average precision used by the selection protocol. |
| How is the one-hour estimate produced? | Join features available at issue time to each cell, score the fitted model, apply calibration and report the state probability for exactly 60 minutes after issue. |
| What does rainfall contribute? | The model receives the latest depth, three-hour total, peak hourly depth and latest change. Rainfall is associated with the simulated target alongside the selected geography. |
| Why include terrain and drainage? | Terrain characterizes where water can collect and move. Mapped drain distance and density, manhole density and built coverage describe local geography relevant to the simulator and feature configuration C. |
| How did you evaluate? | Separate parent storms went to fit, tune, calibration and test. The final 656,270 rows were held out. OPERA temporary water was evaluated separately as an imperfect retrospective proxy. |
| Why do some cells lack estimates? | The 282 existing exclusions comprise insufficient modeled dry land, missing static data or insufficient elevation coverage. Gaps in a rainfall product can also limit an individual replay. |
| What is probability versus accuracy? | Probability describes the model's estimate for one cell and target time. Evaluation metrics summarize scores across held-out rows with known simulated labels. |
| What are the limitations and possible future improvements? | Labels are simulated, rainfall fields are coarse, radar agreement is weak and compatible current rainfall is unavailable. Independent timestamped wet/dry surveys, compatible timely rainfall, and measured drain or tide conditions could support future validation. |

Use [methodology](ml_methodology.md) for exact scores and feature definitions and [architecture](architecture.md) for the data path.
