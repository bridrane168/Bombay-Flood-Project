# Mumbai Flood Lab research update

This document records the previous research snapshot. For the 120-interval archive, expanded storm alignment and latest verification, see the [development and verification report](continuation-report.md).

The working application retains the 2,080-cell ward-clipped grid, original hourly-forecast infrastructure and the unmasked OPERA benchmark. The current study supports three different outputs.

| Output | What is verified | What remains unmeasured |
| --- | --- | --- |
| Historical susceptibility | Locations registered by BMC, date-level reports and the number of local registered sites around each study cell | Citywide recurrence rates, flood probability and predictive skill of the hotspot count |
| Retrospective satellite benchmark | Agreement with OPERA classifications on two held-out September 2025 passes, with and without JRC permanent water | Street flooding, flood onset time, warning lead time, transfer to other seasons or districts |
| One-hour flood forecast | Issue-time feature checks, readiness API, GFS weather capture and prospective observation replay | Operational flood probabilities and independent skill. Verified wet/dry observations, matched gauge receipt histories and static layer validity are missing. |

## Dataset inventory and compatibility

File sizes, metadata and checksums are in the [inventory](inventory.json). The [source catalog](../data/catalog.json), [acquisition notes](acquisition.md) and the receipts alongside raw data retain the original links and source information.

| Provider and dataset | Local coverage, format and usable records | Use, quality and terms |
| --- | --- | --- |
| [NASA IMERG Final V07](https://gpm.nasa.gov/data/imerg) | 102 half-hour HDF5 granules from selected 2020, 2021 and 2025 intervals at 0.1°. Eighteen new 2025 intervals. | mm/h and derived half-hour depths. Earthdata Login for authenticated downloads. Footprint is much coarser than the display grid. Long publication delay limits use to retrospective work. See inventory for interval gaps and invalid precipitation. |
| [NASA OPERA DSWx-S1](https://www.jpl.nasa.gov/go/opera/products/dswx-product-suite/) | 29 V1 30 m binary water GeoTIFFs, nine usable overpasses Jun–Sep 2025. Earthdata distribution. | Pixel classes and valid coverage, publication timestamps from CMR. Invalid classes and overlap conflicts are excluded. Radar can miss water in dense built-up areas. |
| [JRC Global Surface Water V1.5](https://global-surface-water.appspot.com/download) | One ~30 m 2024 seasonality GeoTIFF covering 70–80°E, 10–20°N. Local checksum receipt. | Excludes pixels coded 12 months of water and excludes unknown pixels from the mask experiment. Seasonal water can remain. Public access with attribution to JRC and its partners. |
| [BMC public flood-spot register](https://dm.mcgm.gov.in/) | 110 point locations in the current snapshot, all mapped. Native IDs are duplicated for four records. Provider feature-row ID disambiguates those entries. | Historical susceptibility proxy. Names and wards support manual incident geocoding. No wet/dry time series. Public access is verified. An explicit redistribution license is unconfirmed. |
| [Local incident review](../data/historical-occurrences.json) | 10 location-date reports across three distinct storm periods on 4 July 2020, 15 July 2020, and 18–19 August 2025. JSON has article URLs and BMC site IDs. | Day precision. Coordinate represents a named BMC spot or mapped stretch, with unquantified positional uncertainty. Event counts represent this reviewed sample. Source articles retain their rights. |
| [NOAA GFS archive](https://gdex.ucar.edu/datasets/d084001/) | Two actual one-hour GRIB2 precipitation fields at 0.25°, with run, valid interval, archive object `Last-Modified`, range and SHA-256. | Extracts the nearest grid point to the Mumbai reference location. Both archive timestamps predate the intervals. These timestamps establish archive visibility by cutoff for those files. First official issuance and local receipt in 2025 are unknown. NOAA public data. |
| [Open-Meteo Single Runs](https://open-meteo.com/en/docs/single-runs-api) | Explicit GFS global run captured on 1 Dec 2026 for one native model grid point, with hourly precipitation, initialization and actual receipt. | Prospective weather context. Snapshot storage retains raw JSON and actual receipt time. Requires provider service terms and attribution. Freshness is enforced at 12 hours from initialization. |
| [Pawar and Phade 2019 inundation tables](https://doi.org/10.5281/zenodo.18486214) | CC BY 4.0 ZIP with 8,400 training and 3,600 test feature/label rows. Sentinel bands and indices, DEM, slope, aspect, accumulated rainfall and terrain-derived predictors. | Consensus labels and article results for comparison. Inspected CSVs omit geolocation and observation timestamps. The workspace therefore retains the source for review and uses the independently reproducible OPERA benchmark for local models. |
| [Copernicus GLO-30](https://registry.opendata.aws/copernicus-dem/) | Two geographic tiles mosaicked for Mumbai at approximately 30 m. | Elevation, relief and slope. Copernicus license and attribution retained in the source receipt. |
| [BMC drainage geometry](https://prsrvgisapp.mcgm.gov.in/server/rest/services/mcgm/MCGMGIS_Departments_Master_All_Layers/MapServer) | 34,711 drain lines and 34,431 manholes in raw local sources. | Distances and densities. Drain survey dates and historical coverage remain undocumented. |
| [World Bank package with Mumbai wards](https://reproducibility.worldbank.org/catalog/683/study-description) | 24 ward polygons used to clip 2,080 cells. Geographic source and projected processing GeoJSON/Parquet. | Package describes public-domain source. Confirm ward applicability for forecast evaluation periods. |
| [BMC gauge pilot](https://dm.mcgm.gov.in/) | Four readings across two capture times with actual receipt timestamps. Still zero complete mapped half-hour intervals. | Confirms the pilot collector and 45-minute observation freshness check. No historical issue-time rainfall archive is available from this capture. |

### Time alignment

| Period in UTC | Observations | Overlapping inputs | Forecast-label fitness |
| --- | --- | --- | --- |
| 15 July 2020 | Three source-reviewed location reports with local date precision | Existing IMERG Final daytime context | Context for the event; no verified time-indexed dry observations |
| 18 Aug 22:30 to 19 Aug 04:30, 2025 | Incident reports include 19 August Mumbai locations | 12 new IMERG Final half-hours. GFS run initialized 18 Aug 18:00, archived 21:37, 2.0 mm at its reference grid point from 19 Aug 00:00 to 01:00. | Timing and coverage of confirmed urban flood labels remain insufficient. |
| 27 Sep 22:00 to 28 Sep 01:00, 2025 | OPERA 28 Sep 01:03:18 overpass | Six new IMERG Final half-hours. GFS run initialized 27 Sep 18:00, archived 21:39, 2.8125 mm at its reference grid point from 28 Sep 00:00 to 01:00. | Radar context. Precipitation available from a real archived forecast; OPERA time defines a satellite pass only. |

The 2020 and 2021 rainfall-only windows and other 2025 OPERA passes remain as independent archives. IMERG Final supplies context for the overlapping windows and was excluded from predictor inputs in the named-run and one-hour replay paths.

### Other sources investigated

- The public BMC register was retrieved from `POST https://dmwebtwo.mcgm.gov.in/api/floodSpot/loadAll` with `{}`. Its fields describe locations and nearby stations. BMC's public 2026 bulletins summarize the preceding day. Underlying timestamped water-depth or wet/dry observations remain missing. [BMC Disaster Management](https://dm.mcgm.gov.in/)
- The IITM archive has a public recent-data chart and a catalogued historical MESONET series. The linked archive previously failed TLS verification and the IMD AWS API returned 401. Historical exports and release or receipt evidence require agency access. [IITM data portal](https://ardc-login.tropmet.res.in/) · [MESONET metadata](https://incois.gov.in/essdp/ViewMetadata?fileid=35d50a89-49bf-45eb-af1b-083a3b55ee60) · [IMD API](https://api.imd.gov.in/public/)
- Bhuvan’s 2021 Maharashtra extent examples for Virar and nearby sites have event-date spatial support outside the study area. NDEM, India-WRIS, Copernicus emergency maps, UNOSAT and the MODIS Global Flood Database were considered for event context. No matched subhourly urban wet and dry series was established. River gauge discharge, satellite extent and report-only maps measure different targets. [Bhuvan](https://bhuvan-app1.nrsc.gov.in/disaster/usrtasks/flood/flood.php?uname=empty) · [NDEM](https://ndem.nrsc.gov.in/) · [India-WRIS](https://nwic.in/wris/) · [Copernicus Rapid Mapping](https://mapping.emergency.copernicus.eu/) · [UNOSAT products](https://unosat.org/products) · [Global Flood Database](https://hydroshare.cuahsi.org/resource/6461528501c14f7c9d6b10d20dd4f657/)
- A 2018–2025 Mumbai Sentinel-1 study reports 16 mapped events and provides data on request. The IIT Bombay crowdsourced study establishes context for positive-only reporting. Neither provided a downloadable subhourly paired wet and dry dataset in this check. [Sentinel-1 study](https://www.mdpi.com/2673-4834/7/3/91) · [Crowdsourced Mumbai study](https://arxiv.org/abs/2306.09770)
- Open-Meteo returned HTTP 400 for the named September 2025 GFS model run. A recent run succeeded and NOAA's own object archive supplied the two 2025 fields. ERA5/ERA5-Land, IMERG Early/Late and observed future rain are excluded from the true archived forecast input. IMERG Early's multi-hour latency also limits its use as latest-hour observed rain. [Open-Meteo run archive](https://open-meteo.com/en/docs/single-runs-api) · [NOAA model archives](https://www.ncei.noaa.gov/products/weather-climate-models/global-forecast) · [IMERG latency](https://gpm.nasa.gov/data/imerg)
- WorldCover, GHSL, OSM and soils or tides remain optional study inputs. An independent site observation sample would be needed to evaluate their useful contribution to hour-ahead waterlogging skill. [WorldCover](https://esa-worldcover.org/en/data-access) · [GHSL](https://ghsl.jrc.ec.europa.eu/download.php) · [OpenStreetMap licensing](https://www.openstreetmap.org/copyright)

## Collect and replay future checks

The one-hour target is flood presence at exactly issue time plus 60 minutes. Maintain one record per checked site and target time. A field CSV must supply this header:

```text
site_id,event_id,lon,lat,observed_at,received_at,status,source,confidence
```

Use explicit timestamp offsets and `flooded`, `dry` or `unknown`; use `high`, `medium` or `low` confidence. A declared dry check describes that site. The site replay keeps the geometry and provenance and joins only an exact provider hour received before issue. Missing forecasts and low-confidence outcomes stay missing. Site output is separate from the existing full-cell label contract. The GFS value is for a nearby native forecast point and should be treated as contextual until spatial representativeness is validated.

```powershell
$python = '.venv/Scripts/python.exe'
& $python -m flood.weather --poll-seconds 900
& $python -m flood.site_replay checks.csv
& $python -m flood.readiness
```

The polling command runs in its own terminal. Replay and readiness may run in a second terminal. BMC gauge collection and the reviewed full-cell training contract are in [acquisition](acquisition.md#issue-time-rain-input). For a strictly monitored-site model, retain site identities and evaluate against held-out site observations before any extension to unmonitored areas.

The existing BMC pilot accepts `--poll-seconds 900` to collect and retain the first receipt for each reading. The Predictions screen hides pilot rain amounts after 45 minutes without a recent measurement. These samples cover two stations, and the forecast trainer still requires the approved complete half-hour archive.

## Reproducibility and cleanup

`flood/` contains acquisition, preprocessing, replay, evaluation and Flask routes. `web/` contains the four dashboard sections. `data/raw/` holds source files and receipts, `data/processed/` holds grid-aligned results, and `models/` and `reports/generated/` hold fitted artifacts and measured results. `tests/` contains executable regression checks. The [README](../README.md) provides the local launch and build sequence.

Reacquire the research inputs with `python -m flood.acquire public register`, `python -m flood.acquire public water-mask` and `python -m flood.acquire public research-2019`. Rebuild the two archived weather samples with `python -m flood.gfs_archive 2025-08-18T18 7` and `python -m flood.gfs_archive 2025-09-27T18 7`. Retrieve each retrospective rainfall window from the alignment table with the IMERG `--start`, `--end`, `--login` and `--download` options. The BMC register changes over time. Keep the original snapshot to reproduce this study exactly.

The frontend consolidates the dataset catalog into an API link and removes the old standalone navigation view. The existing models, raw files, calibration data, simulation mode, and tests were preserved. Destructive repository-wide cleanup is deferred because the brief conditions it on completing and validating the full forecasting pipeline. Verified observations and current input coverage still gate that stage.

Verification included rebuilding the grid and both radar experiments, loading both fitted random forests, collecting actual GFS and BMC snapshots, running all 22 Python tests, and building Vite after a clean lockfile install. All four dashboard sections and the masked radar layer loaded in the browser. The one-hour trainer exited with the missing reviewed observations diagnostic and the forecast endpoint correctly returned HTTP 503.
