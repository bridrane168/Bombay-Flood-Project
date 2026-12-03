# Mumbai satellite surface-water benchmark

This experiment estimates whether surface water covers at least 5% of the classified 30 m pixels in each 500 m study cell at a NASA OPERA DSWx-S1 overpass. The NASA reference includes permanent water. The study evaluates retrospective agreement with the radar product. It covers one Mumbai monsoon and two held-out overpasses, which limits generalization. Street-level flood onset, operational warning lead time and live forecast skill remain unmeasured. [NASA JPL product documentation](https://www.jpl.nasa.gov/go/opera/products/dswx-product-suite/)

## Data and replay

- The [source manifest](../data/raw/opera_dswx_s1/catalog.json) identifies 29 NASA Earthdata binary water tiles for June–September 2025, with archive URLs, publication timestamps and SHA-256 checksums. Download the listed files through Earthdata Login to the same directory to recreate the raw inputs. Keep the listed versions so checksum verification succeeds.
- Rasterize the Mumbai ward-clipped grid in UTM 43N at 30 m and align the radar classifications with nearest-neighbor resampling. Count only agreeing classifications where tiles overlap. A cell contributes if it has at least 20 valid pixels and at least 60% classified coverage. Nine overpasses contribute observations. Each has 2,021 of the grid’s 2,080 cells.
- Use the last available water fraction, the historical frequency of crossing the 5% threshold, the time since the last available pass and three terrain features from Copernicus GLO-30. Filter previous passes by the recorded CMR publication timestamp. The benchmark uses the overpass timestamp as its scoring cutoff and has no fixed forecast lead time.
- Eight passes have eligible prior observations. Use the earliest four passes for fitting, the next two for model selection and threshold selection, and September 16 and 28 for testing. The two test dates share the same monitored grid. Each later test pass may use prior radar products published by its cutoff. Logistic regression, a depth-limited decision tree, random forest and histogram gradient boosting are compared on validation data with fixed configurations. Because these test dates were previously reported, the expanded comparison is exploratory.
- A parallel experiment excludes pixels coded as permanent water by the JRC 2024 seasonality layer. Count OPERA water relative to remaining classified pixels. Reject cells with insufficient known JRC coverage, unknown pixels, or too few eligible OPERA pixels. Seasonal water and temporary non-flood water may remain. [JRC data access](https://global-surface-water.appspot.com/download)

## Held-out results

The unmasked passes contain 4,042 scored cell observations, of which 693 meet the 5% water threshold. The masked passes contain 4,000 scored samples with 571 positives. Random forest achieved the highest validation average precision for both targets. Logistic regression achieved the highest test average precision in both comparisons. The reported selection stays fixed by validation performance.

| Method | Unmasked average precision | Unmasked F1 | Masked average precision | Masked F1 |
| --- | ---: | ---: | ---: | ---: |
| Logistic regression | 0.9672 | 0.8894 | 0.9425 | 0.8596 |
| Decision tree | 0.9403 | 0.8398 | 0.9056 | 0.7855 |
| Random forest | 0.9608 | 0.8654 | 0.9363 | 0.8327 |
| Histogram gradient boosting | 0.9564 | 0.8566 | 0.9253 | 0.8210 |
| Prior water fraction | 0.9563 | 0.8692 | 0.9221 | 0.8278 |
| Binary persistence | 0.7711 | 0.8692 | 0.7041 | 0.8278 |
| Training prevalence | 0.1714 | 0.0000 | 0.1428 | 0.0000 |

The selected random forest marginally exceeded the ranked prior fraction in average precision on both comparisons. Its F1 was below binary persistence without the mask and marginally above with the mask. Among the 3,334 masked observations below threshold on the previous available pass, 59 crossed it. Random forest achieved 0.2852 AP, ranking by the prior water fraction achieved 0.2013, and binary persistence achieved 0.0177. Previous available observations were 12–24 days earlier. Validation permutation checks show the largest drops in average precision from shuffling historical water frequency and prior-pass water fraction. The prior gradient-boosting run reported 0.9556 AP and 0.8524 F1 with the unmasked target. Package versions and hashes for the updated comparison are in the machine-readable report.

## Reproduce and inspect

Run `python -m flood.process` with the project inputs, then `python -m flood.satellite`. The latter verifies raw tile checksums and writes fitted models, observation and test-score tables, reference water fractions and the [machine-readable evaluation](../reports/generated/satellite_water.json). Map Explorer serves JRC permanent and seasonal water fractions for 2,023 cells with adequate known coverage. Choose an overpass to view satellite water or held-out model estimates. Model Performance shows the prior-pass baseline and newly wet subset.
