# Mumbai Flood Lab frontend redesign

Mumbai Flood Lab now opens on a dark, map-first workbench for one-hour, grid-level research estimates. The existing Flask API, trained models, thresholds, preprocessing and study geometry supply the application. Historical Replay opens with the backend-selected Random Forest C configuration.

## Layout and interactions

| Workspace | Implemented |
| --- | --- |
| Overview | Five compact KPIs, a prediction toolbar, the interactive Mumbai grid and a side-by-side inspector. Coverage and ranked cells occupy the inspector before a selection. The probability distribution and actual rainfall window appear below the map. |
| Forecast | Issue and valid times, shared input settings, sortable and paginated grid results, ward and risk filters, classification filter, grid search, map links and synchronized analytics. |
| Historical Events | A searchable timeline, date and archive selection, a historical map with selected-day reports or an archived satellite pass, report source links, hourly rainfall and fitted-model replay. |
| Model Analysis | The nine saved fitted configurations, a default-model badge, held-out metric comparison, actual precision–recall curves, confusion matrices and feature importance. |
| Data Explorer | A shared map with grouped shading layers, infrastructure toggles, a source and unit description, opacity, ward and risk filters, and the searchable dataset catalog. |
| Project Information | Study scope, actual fitted configurations, data and feature inputs, the offline training and runtime inference diagram, limitations and links to the research documentation. |

The sidebar collapses on desktop and opens as a drawer on smaller screens. The header reads model and rainfall status from the same forecast state used by the workspaces. Backend, model and data indicators come from the Flask system and prediction options endpoints. Map and inspector stack below 690 px, and mobile prediction controls open on demand. Data tables scroll within their cards.

Historical and custom inputs apply through **Run prediction**. The toolbar prevents duplicate submissions while busy. The prior result is labeled during edits, inference and recoverable request failures. The map reuses its Leaflet Canvas layers when scores change, preserving the view and selection. Expanding the map collapses navigation and keeps the prediction controls, KPIs, inspector and legend available.

## Map and evidence

The initial view fits the original ward-clipped geometry without changing its projection. All 2,080 cells remain interactive. Hover identifies cell probability, risk band, model classification and target time. The inspector explains each unscored cell’s availability and keeps historical evidence alongside the fitted model and environmental details. The binary class uses the fitted model cutoff. The risk color scale uses the application’s probability bands.

The street context uses the existing OpenStreetMap integration with a dark treatment and visible attribution. When tiles are unavailable, the local raster-derived permanent-water reference and the existing grid remain visible. The ward overlay is available from the local Flask service. Drain and manhole geometries load when enabled. Custom tiles and attribution can be configured with `VITE_TILE_URL` and `VITE_TILE_ATTRIBUTION`. [OpenStreetMap tile policy](https://operations.osmfoundation.org/policies/tiles/) · [JRC Global Surface Water](https://global-surface-water.appspot.com/)

## Component architecture and files

| File | Responsibility |
| --- | --- |
| `web/main.ts` and `web/ui.ts` | Application shell, route loading, system indicators, navigation and reusable line icons. |
| `web/data.ts` | API types and resource caching, forecast labels, probability bands, units and formatting. |
| `web/forecast.ts` | Shared draft and applied forecast state, input controls, KPI cards, rainfall and risk analytics, and the forecast table. |
| `web/map.ts` and `web/inspector.ts` | Shared Canvas map, geographic controls, reporting and data overlays, cell selection and grid details. |
| `web/research.ts` | Historical Events, Model Analysis, Data Explorer and Project Information. |
| `web/styles.css` | Theme tokens, shared controls, map and chart styling, responsive layout and reduced-motion rules. |
| `web/export_context.py` and `web/context/` | Rebuild the compact JRC water reference and precision–recall curve display assets from the existing local research artifacts. |
| `index.html`, `.env.example` and `docs/api.md` | Application metadata, favicon and tile configuration notes. |
| `tests/browser_smoke.py` | Production browser checks and optional screenshot capture against real local Flask data. |

The disconnected React prototype and demo data were removed after checking the Vite entrypoint, compiler inputs and project references. The removed files were `src/App.tsx`, `src/main.tsx`, `src/vite-env.d.ts`, `src/styles.css`, `src/leaflet-theme.css`, `src/data/demo.ts`, `src/services/api.ts`, `src/types/index.ts`, `tsconfig.app.json` and its build cache. The original acquisition inventory still records the files present when it was captured.

## Verification

- `npm run build` passed. Flask served the production Vite bundle during the browser run.
- `python -m unittest discover -s tests -v` passed 48 backend and ML tests. The suite checks all nine fitted classifiers against their actual calibrated outputs and compares all 2,080 API geometries against the source grid. The full-grid fixture produced 1,798 scored cells and 282 unavailable cells.
- The Chromium smoke test passed against the production bundle and live local APIs. It checked archived replay, a `2,8,31` mm scenario, model changes, the unavailable Current Rainfall mode, map and inspector controls, grid and table filters, historical evidence, the dataset catalog and evaluation views. A model change updated the selected cell while preserving the map position and its geometry canvas.
- Layout checks passed at 1920 × 1080, 1440 × 900, 1366 × 768 and 820 × 1180 for the map. Navigation and horizontal overflow checks passed across the six workspaces at 390 × 844.

To reproduce the browser checks and screenshots from the project directory:

```powershell
npm.cmd run build
.venv/Scripts/python.exe -m unittest discover -s tests -v
.venv/Scripts/python.exe tests/browser_smoke.py --browser-executable "C:/Program Files/Google/Chrome/Application/chrome.exe" --screenshots docs/frontend-screenshots
```

## Screenshots

| Workspace | Desktop | Mobile |
| --- | --- | --- |
| Overview | [Desktop](frontend-screenshots/desktop-map.png) | [Mobile](frontend-screenshots/mobile-map.png) |
| Forecast | [Desktop](frontend-screenshots/desktop-forecast.png) | [Mobile](frontend-screenshots/mobile-forecast.png) |
| Historical Events | [Desktop](frontend-screenshots/desktop-history.png) | [Mobile](frontend-screenshots/mobile-history.png) |
| Model Analysis | [Desktop](frontend-screenshots/desktop-analysis.png) | [Mobile](frontend-screenshots/mobile-analysis.png) |
| Data Explorer | [Desktop](frontend-screenshots/desktop-layers.png) | [Mobile](frontend-screenshots/mobile-layers.png) |
| Project Information | [Desktop](frontend-screenshots/desktop-project.png) | [Mobile](frontend-screenshots/mobile-project.png) |

## Remaining limitations

- OpenStreetMap tiles did not load in the verification browser. The captures use the local permanent-water reference and study grid. Street and locality labels depend on tile availability.
- The local water context is a simplified display of JRC’s 2024 twelve-month class within a bounded Mumbai window. Ward, grid and infrastructure overlays retain their original geometry.
- The supplied providers do not offer the three timely, compatible hourly observations required by Current Rainfall. The page reports provider compatibility and freshness.
- Historical rainfall summaries use coarser native pixels. The rainfall chart labels the sum of the regional hourly medians separately from cell-specific accumulations.
- The bundled precision–recall curves are sampled from the saved held-out score arrays and tied to the evaluation run ID. Rerun `web/export_context.py` after updating the active evaluation artifacts. Reported metrics describe held-out simulated targets.
