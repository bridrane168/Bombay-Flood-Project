# Data acquisition and verification

Source access was checked on 1 December 2026. Put obtained provider files in `data/raw/` and rerun inventory to capture hashes. Keep source versions, source URLs, acquisition dates, access terms, and original timestamps. The CLI makes explicit transfers only when invoked. Account credentials stay outside the project.

## Flood observations

### BMC and IITM access check, 1 December 2026

Three public BMC monsoon bulletins are saved in `data/raw/labels/source/bmc/` for 17 August, 19 August, and 17 September 2026. The reports cover 24-hour windows ending at 08:00 local time. They contain aggregated rainfall and incident summaries. They do not supply timestamped flood and dry observations for individual cells. Keep them as source context and leave the reviewed observation table empty until eligible records arrive. [BMC monsoon report archive](https://dm.mcgm.gov.in/monsoon-reports-read-more)

For BMC, contact the Disaster Management Department at `disastercontrol3@gmail.com` and ask to be routed to the research data custodian. Request de-identified, georeferenced waterlogging records, observation and report timestamps with time zones, verification status, actively monitored dry locations and times, the official study boundary, and research reuse terms. Ask for a sample covering 15 July 2020 and 17–18 July 2021, or for a matched heavy-rain event and a monitored comparison period if those historical logs are unavailable. [BMC contact and public data pages](https://dm.mcgm.gov.in/)

For rainfall, the public IITM station chart is limited to the previous 24 hours. The Bandra (IMD) sample returned no values on the access date. MoES catalogs a separate historical 15-minute MESONET series, and NCMRWF documents obtaining sub-daily Mumbai records via IITM's dedicated archive. The linked archive failed TLS certificate validation on this access attempt. Use the official IITM ARDC registration/sign-in or request the matching 15-minute historical export from the MESONET data curator at `sunil.khadgarai@tropmet.res.in`. Ask for the station IDs and coordinates, interval timestamps, time zone, quality flags, missing data indicators, initial release or receipt times if retained, and publication/citation terms. Place the original rainfall export under `data/raw/rainfall/source/`. [MESONET research contact](https://mumbairain.tropmet.res.in/) · [MoES dataset metadata](https://incois.gov.in/essdp/ViewMetadata?fileid=35d50a89-49bf-45eb-af1b-083a3b55ee60) · [IITM ARDC signup and sign-in](https://ardc-login.tropmet.res.in/) · [NCMRWF archive access reference](https://www.ncmrwf.gov.in/Reports-eng/UPAL_FINAL_V2.pdf#page=9)

| Source and evidence | Access workflow | Fitness for this target |
| --- | --- | --- |
| BMC Disaster Management, Disaster Data and Statistics and flood preparedness. The Mumbai Climate Action Plan includes waterlogging hotspot locations and 250 m exposure buffers. | Request timestamped incident logs, surveyed dry observations or coverage masks, ward or point coordinates, location precision, data dictionary and research reuse terms through the BMC Disaster Management contacts. | Hotspot maps describe recurring locations and exposure. They provide no observed dry cells or timestamped inundation labels. Logs need confirmation of incident versus report time and explicit survey coverage. |
| ISRO/NRSC Bhuvan, event `08-FL-2021-MH`, Map ID `2021/03`. The Virar West map uses Resourcesat-2 L4FMX imagery from 18 July 2021, issued 19 July 2021. Other tiles list Bharanipada, Tembhi Khodave and Saravali. | Review the public maps. Ask NRSC Disaster Management Support Group for georeferenced inundation polygons or rasters, exact overpass time, validity masks, class definitions and reuse terms. The Virar PDF carries an official-use notice. | Virar is outside the provisional study bounds. Collection title alone does not establish Greater Mumbai coverage. Check clouds, dry coverage, urban detection, spatial overlap and timing independently. Bhuvan's separate experimental Mumbai vulnerability layer contains terrain-derived susceptible areas. |
| NASA LANCE global MODIS and VIIRS flood products, nominal 250 m, one- to three-day composites. | Browse NASA Worldview at candidate dates, inspect clouds and water masks, then obtain authorized files through the product's Earthdata route. Check historical file retention and regional availability before relying on the archive. | Use as supplementary event evidence. Temporal composites, cloud shadows and missed urban water complicate extraction of exact hour labels. |

[BMC Disaster Management](https://dm.mcgm.gov.in/) · [MCAP hotspot map](https://portal.mcgm.gov.in/irj/go/km/docs/documents/Environment/Climate/Mumbai%20Climate%20Action%20Plan.pdf#page=50) · [NRSC flood layers](https://bhuvan-app1.nrsc.gov.in/disaster/usrtasks/flood/flood.php?uname=empty) · [NRSC Virar map](https://bhuvan-app1.nrsc.gov.in/disaster/usrtasks/flood/doc/Mumbai_floods_18jul_VAP_tile3.pdf) · [NASA LANCE flood products](https://lance.modaps.eosdis.nasa.gov/flood/)

Store original materials under `data/raw/labels/source/`. Maintain a review log recording event ID, observation timestamp or explicit precision, delivery time if applicable, geometry or georeference, source/reviewer, confidence, survey footprint, water mask, license and known limitations. Group all adjacent snapshots from the same storm under one ID. Keep unobserved and ambiguous areas out of the normalized rows.

### Reviewed label input

For reviewed GeoJSON point/polygon data, attach the following fields to each feature. Use polygons to establish fully observed dry cells and positive polygons or confirmed positive points to establish observed flooding. Use ISO 8601 timestamps with a timezone and exact minute alignment to the half-hour target grid. Retain the original report time separately. Skip records whose effective observation time cannot be aligned at the agreed precision. Do not snap publication timestamps into the label grid.

```powershell
python -m flood.labels --input data/raw/labels/source/reviewed.geojson
```

The normalized CSV and receipt are saved under `data/processed/labels/`. A reviewed, already normalized CSV can instead be placed at `data/raw/labels/observations.csv` and takes precedence. Its header is:

```text
cell_id,event_id,observed_at,flooded,confidence,review_status,source,geometry_ref,limitations,coverage_basis
```

Add the optional `available_at` column or feature property when original receipt records exist. Use an explicit timezone. Leave unavailable values blank. Persistence uses only a verified recent state whose recorded receipt was on or before issue time.

Use `0` for an affirmatively observed dry cell and `1` for observed flooding. Use `verified` and `high` or `medium` after independent review. Provide a link or archival reference, source geometry ID, explicit observation coverage basis and recorded limitations per row. For example, a survey polygon can support a dry label only when it covers the full analyzed cell. Geometry normalization rejects overlapping labels at the same cell/time for explicit adjudication.

## Historical IMERG and other rainfall sources

Search for NASA GES DISC collection `GPM_3IMERGHH` version `07`, DOI 10.5067/GPM/IMERG/3B-HH/07. The official CMR collection entry checked on 1 December 2026 listed 1998-01-01 through 2025-09-30 UTC. Verify coverage for each target window at acquisition time. Choose several monsoon seasons after identifying verified events and independent surveyed controls, with at least 25 hours of lead-in for rainfall feature development. The source is half-hourly, nominal 0.1°, WGS84 lon/lat with UTC times and mm/h. Typical Early, Late and Final delivery is around 4 hours, 12–14 hours and 3.5 months, respectively. This prototype reads Final as a retrospective archive. [NASA product and latency](https://gpm.nasa.gov/data/imerg) · [NASA CMR collection metadata](https://cmr.earthdata.nasa.gov/search/collections.umm_json?short_name=GPM_3IMERGHH&version=07&provider=GES_DISC)

1. Register with [NASA Earthdata Login](https://urs.earthdata.nasa.gov/users/new) and authorize GES DISC when prompted.
2. Use [GES DISC data access](https://disc.gsfc.nasa.gov/datasets/GPM_3IMERGHH_07/summary) to select the Mumbai area and event time windows. Original HDF5 granules remain global. Use the native V07 HDF5 format for this code. Provider NetCDF or variables-only subsets can be stored under raw for separate adapter development.
3. Place files under `data/raw/imerg/` without replacing the supplied June files. Use one production version for each processed archive. The reader checks headers, file names, product DOI, interval bounds, rate units and grid spacing, and refuses duplicate intervals.
4. For command-line acquisition, install the NASA Earthdata client and use the explicit download switch. Without it, the command reports matching granules from public CMR discovery. Repeat across date windows. Date end is exclusive. Choose calendar dates in UTC or half-hour ISO UTC timestamps. The bounding box filters granule discovery.

```powershell
python -m pip install "earthaccess>=1,<2"
python -m flood.acquire imerg --start 2020-07-15T03:00:00Z --end 2020-07-15T09:00:00Z
python -m flood.acquire imerg --start 2020-07-15T03:00:00Z --end 2020-07-15T09:00:00Z --download
python -m flood.acquire imerg --start 2021-07-17T16:00:00Z --end 2021-07-18T04:00:00Z --download
```

The two windows above were downloaded and verified locally using the configured netrc login. IMD documents rainfall in these periods. Use confirmed spatial flood and dry observations to select model-development windows. [IMD 2020 Mumbai bulletin](https://mausam.imd.gov.in/backend/assets/press_release_pdf/IMD_Special_bulletin_on_Mumbai_ongoing_Heavy_rainfall_spell.pdf) · [IMD 2021 rainfall report](https://mausam.imd.gov.in/backend/assets/press_release_pdf/ERF_F1_dated_22_July_2021.pdf)

 On Windows, Earthaccess defaults to the _netrc file; if your existing Earthdata login is configured in .netrc, set the NETRC environment variable to that path and select the netrc login strategy. NASA EOSDIS data use and citation guidance applies. [EOSDIS guidance](https://earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance)

The IMD official daily 0.25° rainfall download page advertises a 1901–2024 archive and documents citation. It can be stored for retrospective context under `data/raw/rainfall/source/`. Use the separate IMD Data Service Portal to check availability, lead time, tariffs and terms for Mumbai station data. Ask IMD or BMC for half-hour or finer gauge or radar records and documented contemporaneous release/receipt timing. City availability is unconfirmed. Daily product estimates alone cannot supply the half-hour inputs. [IMD daily gridded product](https://www.imdpune.gov.in/cmpg/Griddata/Rainfall_25_Bin.html) · [IMD Data Service Portal](https://dsp.imdpune.gov.in/home_freedataaccess.php)

### Issue-time rain input

Use the agency exports and documented product settings for both training and live operation. The station ingestion command accepts a station inventory CSV with `station_id,lon,lat` in WGS84 and 15-minute rainfall depths in millimetres. Standardize provider output to these CSV headers before ingestion:

| Input | Columns |
| --- | --- |
| Historical station readings | `station_id,end_utc,rain_mm,product_id,available_utc` |
| Live station readings | `station_id,end_utc,rain_mm,product_id` |

Use explicit time zones and exclude provider-supplied suspect or missing readings when standardizing. Historical `available_utc` must come from recorded provider delivery or ingestion logs. Live availability is recorded at the end of a successful download or local file read. Repeated polls preserve the first receipt. A revised value is counted and ignored while new intervals in the same batch are retained. Two consecutive quarter hours from the same station are required for each half-hour depth. Each cell is assigned to its nearest station within the stated distance limit and keeps that assignment across outages. A missing reading leaves a gap.

```powershell
# After adding the wards, approved provenance and reviewed flood observations.
python -m flood.gauges --stations data/raw/rainfall/source/stations.csv --product YOUR_PRODUCT --max-distance-m REVIEWED_DISTANCE archive data/raw/rainfall/source/historical.csv
python -m flood.readiness
python -m flood.model

# After authorizing a compatible live CSV endpoint with the same station metadata and mapping distance.
python -m flood.gauges --stations data/raw/rainfall/source/stations.csv --product YOUR_PRODUCT --max-distance-m REVIEWED_DISTANCE live --endpoint https://your-provider.example/station-rain.csv --poll-seconds 60

# Export actually recorded live receipts for future historical evaluation.
python -m flood.gauges --product YOUR_PRODUCT export-receipts data/raw/rainfall/source/recorded-receipts.csv
```

Use `live --file <path>` for a provider-delivered CSV. Omit `--poll-seconds` for a single capture. Set `MUMBAI_GAUGE_FEED_TOKEN` outside the repository if the HTTPS endpoint uses bearer authentication. Keep the same station CSV, product ID and reviewed distance for historical and live ingestion. The archive and issued model bind the mapping identity and the API rejects a different live mapping. The collector retains the prior snapshot after a failed poll and the API checks the expected interval and actual receipt times at every issue.

### Public BMC gauge pilot

BMC’s disaster-management page publishes a latest 15-minute rainfall depth in millimetres per AWS station. The endpoint used by that public view returned measurement timestamps without a timezone offset. A limited pilot interpreted them as Mumbai local time and retained original payloads and actual UTC receipt times. The initial run recorded two real gauge readings, from Kurla Fire Station and Aadarsh Nagar School in Worli, and no complete half-hour station intervals. The pilot uses a 1 km mapping radius and does not establish either citywide coverage or an historical archive. Confirm the timestamp convention, permission for repeated use, latency and coverage before operational use. [BMC dashboard](https://dm.mcgm.gov.in/) · [BMC monitoring and interval specification](https://portal.mcgm.gov.in/irj/go/km/docs/documents/Tenders/ETH/ETH_8000035639_140323.pdf#page=46)

```powershell
python -m flood.bmc_rain --stations data/raw/rainfall/source/bmc_pilot_stations.csv --max-distance-m 1000 --source-timezone Asia/Kolkata
python -m flood.gauges --product BMC_DM_AWS_15M export-receipts data/raw/rainfall/source/bmc_pilot_receipts.csv
```

BMC’s flood-spot register returned 110 entries with monitored locations and station associations. Its response had no time-indexed flood states or surveyed dry observations. Request the underlying water-depth or wet/dry telemetry, including downtime and quality flags, and the matching AWS archive with release or receipt records. Request the drainage survey dates and applicable dates for the ward layer alongside them. IMD’s AWS endpoint returned HTTP 401 and routes access through its account portal. [BMC Disaster Management](https://dm.mcgm.gov.in/) · [IMD API access](https://api.imd.gov.in/public/)

Prepare `data/raw/rainfall/archive.parquet` and `data/raw/rainfall/current.parquet` with columns `cell_id`, `end_utc`, `available_utc`, `rain_mm` and `product_id`. Each row is a half-hour depth for a cell. Resample with an explicitly documented spatial assignment and time aggregation method appropriate to the provider. Keep data gaps as missing rows. Use the time the original value was actually available to the prediction system. Retain the original feed and receipt logs and avoid revised values that were not available at the issue time. Choose a verified fixed processing delay of 0, 30 or 60 minutes, then use the same product and delay for archive and current files. At inference, the current file needs the expected latest interval and the previous 47 contiguous intervals for each scored cell.

## Terrain

The project downloaded the two WGS84 GLO-30 Public tiles needed by the provisional rectangle from the Copernicus public AWS bucket. Keep originals in `data/raw/terrain/copernicus/`. To reproduce the download and mosaic run:

```powershell
python -m flood.acquire copernicus --accessed-on 2026-12-01 --bbox 72.77 18.88 72.99 19.29
```

Use the date the source was actually accessed. Add `--local-only` after manually placing the same COG tiles to build a mosaic offline. Access in the [Copernicus Browser](https://browser.dataspace.copernicus.eu/) is also available with an account. Select GLO-30, export covering tiles, retain the product metadata and license, and assemble a one-band georeferenced `data/raw/terrain/dem.tif` covering the final boundary and buffer. This manual TIFF overrides the Copernicus mosaic and the original TIFF. The original raster remains useful for inspection when neither replacement is present. [AWS public dataset](https://registry.opendata.aws/copernicus-dem/) · [Copernicus license and source notice](https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM)

## BMC boundary and drainage

The processed grid now uses 24 Mumbai administrative ward polygons from the MCGM/OpenCity dataset included in the World Bank reproducibility package, where the ward data is listed as public domain. The original package and its license are in `data/raw/boundary/source/`. The WGS84 ward GeoJSON and a source receipt are in `data/raw/boundary/`. All 24 expected ward IDs and geometries were checked before preprocessing. Confirm the boundary's validity dates and suitability for the selected historical storms before signing off on forecast use. [World Bank source and access terms](https://reproducibility.worldbank.org/catalog/683/study-description) · [BMC ward viewer](https://portal.mcgm.gov.in/irj/portal/anonymous/BMC-on-Map-Wards-Offices?guest_user=english)

The drain and manhole files are read from their original paths. Request data dictionary, valid-from and survey dates, outfalls, pumps, tide gates, operational records, coverage/condition data and reuse rights from BMC before interpreting them hydraulically. Water masks, shoreline, tides and impervious surfaces could support later modeling after independent coverage and licensing review. Population and infrastructure belong in a separate impact analysis.

## Sign off model input provenance

Create `data/raw/provenance.json` with objects `boundary`, `terrain`, `drainage` and `issue_rain`. This file records a review performed by the researcher with source evidence.

| Record | Required keys |
| --- | --- |
| Boundary, drainage, terrain | `review_status` set to `verified`, `source`, `access_terms`, `valid_from_utc`, and `sha256` mapping relative source paths to hashes |
| Terrain | Also `vertical_units` as `m` and `vertical_datum`. For an AWS mosaic, include both raw Copernicus tiles and the processed mosaic. |
| Issue rain | `review_status` set to `verified`, `source`, `access_terms`, `product_id`, `availability_evidence`, integer `lag_minutes` |

The hashes are available in `data/processed/metadata.json` inputs. Valid-from means a layer can defensibly represent conditions in the modeled period. Similar file counts do not establish historical representativeness. After adding data, rerun inventory, preprocessing, optional geometry normalization, then training. Re-run preprocessing and retrain when the grid, feature sources, rain availability policy, or frozen labels change.

The product publisher dates the underlying Copernicus DEM TanDEM-X acquisitions to 2011–2015 and notes that older elevation models fill some gaps. This evidence establishes the broad sensing vintage. The static-input review still needs the local layers’ applicability to the selected forecast periods, particularly the drainage survey and ward boundaries. [Copernicus DEM product and vintage](https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM)
## Storm windows added in this session

The NASA acquisitions below use an Earthdata Login authorized for GES DISC. On Windows, set `NETRC` to the path of an existing authorized `.netrc` if the default `_netrc` is absent. Boundaries use UTC and an exclusive end.

```powershell
python -m flood.acquire imerg --start 2024-07-07T19:30Z --end 2024-07-08T01:30Z --login netrc --download
python -m flood.acquire imerg --start 2025-08-18T02:30Z --end 2025-08-18T05:30Z --login netrc --download
python -m flood.acquire public imd-2025
python -m flood.acquire public iflows
7..8 | ForEach-Object { python -m flood.gfs_archive 2024-07-07T18 $_ }
8..12 | ForEach-Object { python -m flood.gfs_archive 2024-07-07T12 $_ }
8..12 | ForEach-Object { python -m flood.gfs_archive 2025-08-17T18 $_ }
8..10 | ForEach-Object { python -m flood.gfs_archive 2025-08-18T18 $_ }
python -m flood.process
python -m flood.history
```

NOAA GFS acquisition preserves the GRIB2 range and source checksum of the newest field and, where required, the preceding accumulation in the same cycle. The later AWS `Last-Modified` of the two fields gates each recovered hour. Use signed-off local receipts to show which data a historical operational application had received. The retrospective archive reconstructs potential availability independently of a local deployment.

The prospective `flood.weather --poll-seconds 900` command records the forecast cycle initialization, valid times, exact request, receipt time, source coordinates and raw payload. The `--with-gfs` model mode uses only `open-meteo-gfs-global-nearest-mumbai-v1` captures at consistent native coordinates and an actual receipt by the start of the exact target interval. Historical GFS GRIB2 at 0.25° uses a separate data contract.

The `flood.site_replay` CLI joins reviewed site checks to exact prospective forecast hours and the processed grid. Optional CSV fields `depth_cm` and `positional_uncertainty_m` must be nonnegative, or may be left blank. A point with an uncertainty radius spanning the mesh boundary is retained with an empty `context_cell_id`. `flooded_at_site` remains the site outcome; solely the separately reviewed cell contract feeds `flood.model`.
