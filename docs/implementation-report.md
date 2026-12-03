# Implementation report

## Delivered

- A new Python processing and modeling implementation in `flood/`, a new TypeScript and Leaflet dashboard in `web/`, and a loopback Flask API. The build starts at `web/main.ts`.
- An inventory covering the 53 original dataset files, 36 additional IMERG granules, two newly downloaded Copernicus tiles, and a derived mosaic. File-level metadata and SHA-256 checksums are in [inventory.json](inventory.json). The original dataset paths and assets were preserved.
- Configurable Copernicus and NASA acquisition commands, manual placement paths, reviewed label normalization, and a [data catalog](../data/catalog.json) that describes actual coverage and access.
- A projected 500 m grid, two clipped drainage layers, elevation and slope/relief, native-pixel rainfall mapping, GeoParquet/Parquet outputs and a checksum-verified processed manifest. The 24 downloaded and geometrically validated administrative wards clip the study to 2,080 cells and 12 native IMERG pixels. The selected archive contains 84 half-hour intervals across three windows in 2020 and 2021. [Public ward source](https://reproducibility.worldbank.org/catalog/683/study-description)
- A readiness audit plus historical 15-minute gauge import, live HTTPS or local CSV collection, and persistent first receipts for future historical replay. A one-shot public BMC pilot captured two station intervals and zero complete mapped half-hours. Live predictions require the same approved product and station mapping as training. [BMC gauge dashboard](https://dm.mcgm.gov.in/)
- A training workflow with logistic regression, random forest and training-prevalence baselines, issue-time feature alignment and chronological event validation. The API requires matched evaluation, model and data evidence before serving predictions.
- A dashboard with map layers, cell inspection, timeframe and event controls, data source cards, evaluation views, unavailable and stale data states, and a separate three-frame fictional demo.

## Verification

- Decoded all 84 HDF5 precipitation headers and checked local quality and time continuity. Compared every CSV export geometry to its matching GeoJSON feature. BMC public service feature counts matched the local drain and manhole files.
- Acquired and inspected two public GLO-30 GeoTIFFs, rebuilt their mosaic, and reran inventory and preprocessing with the new source. Verified all generated table checksums and the rainfall and grid counts.
- Ran the production Vite build and seven Python regression tests. Tests cover strict timestamps, antecedent rainfall continuity and data availability, event split separation, malformed API inputs, research prediction refusal and demo isolation.
- Ran Chromium browser checks at desktop and mobile sizes, including layer fetches, a rainfall timeline change, cell lookup, synthetic frame selection, dataset navigation and unavailable performance. Core map controls were exercised without an external basemap connection.

## Remaining evidence

| Dependency | What remains |
| --- | --- |
| Verified flood/dry observations | Obtain independent event and control coverage at known times with sufficient local spatial detail. The BMC hotspot map and public flood composites do not provide that data contract. |
| Historical rain | The authenticated NASA client added two bounded monsoon windows. Extend the retrospective archive around verified periods, retain sufficient lead-in time, and obtain surveyed controls. |
| Issue-time rain | Obtain a relevant low-latency provider, archive the data received by each forecast issue, and use the same product for current inputs. |
| Boundary and drainage | Twenty-four licensed ward polygons are in use. Confirm their applicability to the selected historical periods and verify drainage survey dates and permissions. |
| Forecast performance | No trained research model or validation metrics exist with the current inputs. The prediction and performance routes return unavailable, and the label gate stops training before fitting. |

The [acquisition guide](acquisition.md), [methodology and data dictionary](methodology.md), and [API reference](api.md) describe how to reproduce the project and add missing evidence.
