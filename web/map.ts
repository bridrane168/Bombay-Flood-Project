import L from 'leaflet';
import type { FeatureCollection, Geometry } from 'geojson';
import 'leaflet/dist/leaflet.css';
import {
  el, fmt, html, option, pct, resource, riskLevels, risks, riskToken, time,
} from './data';
import type { Cell, CurrentRainfall, Events, Forecast, Grid, History, Prediction, Risk, SatelliteLayer } from './data';
import { classification, currentPanel, distributionPanel, forecast, forecastStats, forecastStatus, mountControls, mountResponsiveControls, rainfallPanel,
  riskOptions } from './forecast';
import { cellDetails, inspectorIdle } from './inspector';
import { icon, iconButton } from './ui';

const mapLayers = {
  probability: 'ML flood probability', rainfall: 'Previous-hour rainfall', elevation: 'Elevation',
  slope: 'Slope', relief: 'Terrain relief', land: 'Built-up land cover', drainage: 'Drainage density',
  incidents: 'Historical flood incidents', satellite: 'Historical satellite observations',
  grid: 'Study grid',
};
type Layer = keyof typeof mapLayers;
const infrastructure = { wards: 'Mumbai ward boundaries', drains: 'Storm-water drains', manholes: 'Manhole locations' };
type Infrastructure = keyof typeof infrastructure;
type Vector = FeatureCollection<Geometry, Record<string, unknown>>;
const cool = ['#2d5984', '#4180a7', '#50a5c8', '#67c4de', '#a6edff'];
const earth = ['#407063', '#55916e', '#80ad72', '#becc81', '#f0df98'];
const range = {
  rainfall: { bins: [1, 5, 15, 30], colors: cool, unit: 'mm', title: 'Previous completed hour' },
  elevation: { bins: [5, 20, 50, 100], colors: earth, unit: 'm', title: 'Mean elevation' },
  slope: { bins: [2, 5, 10, 20], colors: earth, unit: '°', title: 'Mean slope' },
  relief: { bins: [5, 15, 35, 75], colors: earth, unit: 'm', title: 'Terrain relief' },
  land: { bins: [10, 25, 50, 75], colors: earth, unit: '%', title: 'Built-up fraction' },
  drainage: { bins: [1, 3, 6, 12], colors: cool, unit: 'km/km²', title: 'Mapped drain density' },
  satellite: { bins: [1, 5, 20, 50], colors: cool, unit: '%', title: 'OPERA detection frequency' },
};


const layerGroups = [
  ['Prediction', ['probability', 'grid']], ['Weather', ['rainfall']], ['Geography', ['elevation', 'slope', 'relief']],
  ['Infrastructure', ['drainage']], ['Urban characteristics', ['land']], ['Historical evidence', ['incidents', 'satellite']],
] as const;
const overlayColors = { wards: '#80b8e7', drains: '#49b5e0', manholes: '#baa4fc' };
const layerSources: Record<Layer, string> = {
  probability: 'Phase 2 fitted classifier · probability of the simulated one-hour target.',
  rainfall: 'Depth from the completed issue-time rainfall window, in millimetres.',
  elevation: 'Copernicus DEM GLO-30 · mean elevation in metres.',
  slope: 'Copernicus DEM GLO-30 · mean slope in degrees.',
  relief: 'Copernicus DEM GLO-30 · local terrain relief in metres.',
  land: 'ESA WorldCover 2021 · built-up fraction of each cell.',
  drainage: 'BMC storm-water network · kilometres of mapped drains per square kilometre.',
  incidents: 'BMC register and dated reports · documentary evidence.',
  satellite: 'NASA OPERA and Copernicus EMS GFM · temporary water observations.',
  grid: 'Ward-clipped nominal 500 m study grid · available for all 2,080 cells in the local dataset.',
};
const opacityKey = 'mumbai-map-opacity';
const mapMemory: { view?: { center: L.LatLng; zoom: number }; selected?: string } = {};

type Workspace = 'overview' | 'explorer' | 'history';
export function mapPage(container: HTMLElement, params: URLSearchParams, workspace: Workspace = 'overview'): () => void {
  const overview = workspace === 'overview';
  const explorer = workspace === 'explorer';
  const requestedLayer = params.get('layer');
  let layer: Layer = requestedLayer && Object.hasOwn(mapLayers, requestedLayer) ? requestedLayer as Layer : 'probability';
  let passId = params.get('pass') ?? '';
  const eventId = params.get('event') ?? '';
  const eventDate = params.get('date') ?? '';
  const overlaysRequested = params.get('overlay');
  const layers = `<div class="map-tools">
    <label ${workspace === 'history' ? 'hidden' : ''}>Grid shading <select id="map-layer">${layerGroups.map(([group, layers]) =>
      `<optgroup label="${group}">${layers.map(key => option(key, mapLayers[key], layer)).join('')}</optgroup>`).join('')}</select></label>
    ${explorer ? '<p id="layer-source" class="layer-source"></p>' : ''}
    <label id="satellite-control" hidden>Satellite overpass <select id="satellite-pass"><option value="">All OPERA overpasses</option></select></label>
    <label id="map-risk-control" ${workspace === 'history' ? 'hidden' : ''}>Risk filter <select id="map-risk">${riskOptions()}</select></label>
    <label ${workspace === 'history' ? 'hidden' : ''}>Ward <select id="map-ward" aria-label="Ward"><option value="">All wards</option></select></label>
    <label class="opacity-control">Grid opacity <output id="opacity-value"></output>
      <input id="map-opacity" aria-label="Grid opacity" type="range" min="15" max="95" step="5"></label>
    <fieldset id="overlays"><legend>Boundaries & infrastructure</legend>
      ${Object.entries(infrastructure).map(([key, name]) => `<label><input type="checkbox" value="${key}"
        ${key === overlaysRequested ? 'checked' : ''}>${name}</label>`).join('')}
      <label><input type="checkbox" value="basemap" checked>Street basemap</label>
    </fieldset>
  </div>`;
  container.innerHTML = `<div id="map-presentation" class="map-screen ${workspace}">
    ${overview ? `<div class="page-title overview-title"><div><h1>Mumbai Flood Overview</h1><p>Grid-level one-hour flood risk estimates</p></div>
      <a class="subtle-link" href="#project">${icon('info', 14)} About this research prototype</a></div>
      <section class="stats forecast-stats" id="stats" aria-label="Prediction summary"></section>
      <details id="map-input-disclosure" class="map-input-disclosure" open><summary>Prediction inputs</summary><div id="map-inputs"></div></details>
      <div class="notice forecast-notice" id="forecast-status" role="status"></div>` : ''}
    <div class="map-workspace">
      <section class="map-card card" aria-label="Study map" id="map-card">
        <div class="map-header"><div class="map-heading">${icon('map', 17)}<div><h2>${workspace === 'history' ? 'Historical map' : 'Mumbai study area'}</h2>
          <span id="map-meta">Loading study geography…</span></div></div>
          <div class="map-actions">
            ${!explorer ? `<details class="map-layer-menu" id="layer-disclosure"><summary>${icon('layers', 15)} <span>Layers</span></summary>${layers}</details>` : ''}
            ${iconButton('reset-map', 'focus', 'Fit study area')}
            ${iconButton('fullscreen-map', 'expand', 'Expand map workspace', 'aria-pressed="false"')}
          </div>
        </div>
        <div class="map-frame"><div id="map" role="region" aria-label="Interactive map of the Mumbai study area"></div>
          <div class="map-key" title="WGS 84 · latitude / longitude">${icon('target', 13)}<span id="map-coordinates" class="mono"></span></div>
          <div id="legend" class="legend" aria-label="Map legend"></div></div>
        <p class="map-foot" id="map-message" role="status"></p>
      </section>
      <aside class="inspector card" id="inspector" aria-label="Grid Inspector">
        ${workspace === 'history' ? '<section class="history-map-note" id="history-map-note"></section>' : ''}
        ${explorer ? `<div class="explorer-tools"><div class="panel-title"><h2>Map layers</h2>${icon('layers')}</div>${layers}
          <a href="#dataset-catalog" id="catalog-jump">Browse dataset catalog ${icon('arrow', 14)}</a></div>` : ''}
        <div class="panel-title inspector-title"><h2>Grid Inspector</h2>${icon('focus')}</div>
        <form id="cell-search"><label class="sr-only" for="cell-id">Study cell ID</label>
        <div class="search">${icon('search', 15)}<input id="cell-id" placeholder="Search grid ID…" autocomplete="off" spellcheck="false"><button>Find</button></div>
        <p id="cell-error" role="status" hidden>No study cell matches this ID.</p></form>
        <div id="cell-detail">${inspectorIdle()}</div>
      </aside>
    </div>
    ${overview ? '<div id="map-analytics" class="evaluation-grid map-analytics"></div>' : ''}
  </div>`;
  const mobile = matchMedia('(max-width: 690px)');
  const stopSizing = overview ? mountResponsiveControls(el('map-input-disclosure')) : () => {};


  const mapNode = el('map');
  const app = document.querySelector('#app')!;
  const tokens = getComputedStyle(document.documentElement);
  const colors = Object.fromEntries(riskLevels.map(risk => [risk, tokens.getPropertyValue(riskToken(risk)).trim()])) as Record<Risk, string>;
  const muted = colors.unavailable;
  // Finish view changes synchronously so route changes cannot leave Leaflet animations on a detached map.
  const map = L.map(mapNode, { preferCanvas: true, minZoom: 8, maxZoom: 18, scrollWheelZoom: false,
    zoomAnimation: false, inertia: false, zoomSnap: .1, zoomDelta: .75, attributionControl: false })
    .setView([19.08, 72.89], 10.5);
  L.control.attribution({ prefix: false }).addTo(map);
  L.control.scale({ imperial: false }).addTo(map);
  const localContext = map.createPane('local-context');
  localContext.style.zIndex = '220';
  localContext.style.pointerEvents = 'none';
  const vectors = map.createPane('infrastructure');
  vectors.style.zIndex = '430';
  vectors.style.pointerEvents = 'none';
  const spotlight = map.createPane('spotlight');
  spotlight.style.zIndex = '460';
  spotlight.style.pointerEvents = 'none';
  const topology = L.canvas({ pane: 'infrastructure' });
  const incidents = L.layerGroup().addTo(map);
  const hover = L.tooltip({ direction: 'top', offset: [0, -6], opacity: .96 });
  const overlays = new Map<Infrastructure, L.GeoJSON>();
  const overlayMessages = new Map<Infrastructure | 'basemap', string>();
  const tileUrl = import.meta.env.VITE_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
  const toggleBasemap = L.tileLayer(tileUrl, {
    className: tileUrl.includes('tile.openstreetmap.org/') ? 'osm-night' : '',
    keepBuffer: 1,
    attribution: import.meta.env.VITE_TILE_ATTRIBUTION ||
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
  });
  const fallbackAttribution = 'Water reference · <a href="https://global-surface-water.appspot.com/download" title="JRC Global Surface Water">Source: EC JRC/Google</a>';
  function setBasemapAvailability(available: boolean) {
    mapNode.classList.toggle('has-street-tiles', available);
    if (!waterReference) return;
    if (available) map.attributionControl.removeAttribution(fallbackAttribution);
    else map.attributionControl.addAttribution(fallbackAttribution);
  }

  let waterReference = false;

  let destroyed = false;
  let grid: Grid | undefined;
  let geo: L.GeoJSON | undefined;
  let highlight: L.GeoJSON | undefined;
  let active: Cell | undefined;
  let events: Events | undefined;
  let satellite: SatelliteLayer | undefined;
  let evidence: Record<string, History> | undefined;
  let layerError = '';
  let gridError = '';
  let risk: Risk | '' = '';
  let ward = '';
  let opacity = Number(sessionStorage.getItem(opacityKey) ?? 60) / 100;
  let renderId = 0;
  let predictions = new Map<string, Prediction>();
  const cells = new Map<string, Cell>();

  function reading(cell: Cell): number | null | undefined {
    const properties = cell.properties;
    const row = predictions.get(properties.cell_id);
    switch (layer) {
      case 'probability': return row?.flood_probability;
      case 'rainfall': return row?.rain_60m_mm;
      case 'elevation': return properties.elevation_m;
      case 'slope': return properties.slope_deg;
      case 'relief': return properties.relief_m;
      case 'land': return properties.worldcover_built_fraction_2021 == null ? null : properties.worldcover_built_fraction_2021 * 100;
      case 'drainage': return properties.drain_density_km_km2;
      case 'satellite': {
        const fraction = passId ? satellite?.values[properties.cell_id] :
          (row?.historical_flood_information ?? evidence?.[properties.cell_id])?.opera_detection_frequency;
        return fraction == null ? null : fraction * 100;
      }
      default: return null;
    }
  }

  function style(cell: Cell): L.PathOptions {
    const row = predictions.get(cell.properties.cell_id);
    const value = reading(cell);
    const band = row?.risk_level ?? 'unavailable';
    const dimmed = Boolean((risk && band !== risk) || (ward && cell.properties.ward !== ward));
    let color = muted;
    if (layer === 'probability') color = colors[band];
    else if (layer !== 'incidents' && layer !== 'grid' && value != null) {
      const scale = range[layer];
      color = scale.colors[scale.bins.filter(bin => value >= bin).length];
    }
    const shaded = layer !== 'grid' && layer !== 'incidents';
    return { color: shaded ? '#0b1a26' : '#89aabc', weight: shaded ? .7 : .65, opacity: dimmed ? .36 : .75,
      fillColor: color, fillOpacity: dimmed ? .055 : !shaded ? .045 : value == null ? opacity * .57 : opacity };
  }

  function legend() {
    const swatch = (color: string, text: string, units = '') =>
      `<div class="legend-row"><i style="background:${color}"></i><span>${html(text)}</span><small>${html(units)}</small></div>`;
    let label: string = mapLayers[layer];
    let rows: string;
    if (layer === 'probability') {
      rows = riskLevels.map(level => swatch(colors[level], risks[level].name, risks[level].range)).join('');
    } else if (layer === 'incidents') {
      rows = swatch('#f66c98', 'Dated waterlogging report') + swatch('#80b8e7', 'BMC registered site');
    } else if (layer === 'grid') {
      rows = swatch('#89aabc', 'Nominal 500 m grid');
    } else {
      const { bins, colors, unit, title } = range[layer];
      label = layer === 'satellite' && passId ? 'Observed temporary water or flood fraction' : title;
      rows = colors.map((color, index) => swatch(color, index === 0 ? `<${bins[0]} ${unit}`
        : index === bins.length ? `≥${bins[index - 1]} ${unit}` : `${bins[index - 1]}–<${bins[index]} ${unit}`)).join('')
        + swatch(muted, 'Unavailable');
    }
    rows += Array.from(overlays).filter(([, overlay]) => map.hasLayer(overlay)).map(([key]) =>
      swatch(overlayColors[key], infrastructure[key])).join('');
    el('legend').innerHTML = `<strong>${html(label)}</strong>${rows}`;
    if (explorer) el('layer-source').textContent = layer === 'rainfall' && forecast.result ?
      `${forecast.result.rainfall.name} · previous completed hourly depth in mm.` : layerSources[layer];
  }

  function message() {
    const notes = [gridError, layerError, ...overlayMessages.values()].filter(Boolean);
    if (layer === 'rainfall') notes.unshift(forecast.result?.rainfall.native_resolution_deg ?
      `${forecast.result.rainfall.name} · native ${forecast.result.rainfall.native_resolution_deg}° pixels reused across the 500 m grid.`
      : forecast.result?.mode === 'scenario' ? 'Uniform hypothetical hourly rainfall in mm.' : 'No rainfall values are available for this selection.');
    if (layer === 'probability') notes.unshift('Flood classification uses the fitted model cutoff.');
    if (layer === 'incidents') notes.unshift('Reports and the BMC register have uneven coverage. Unmarked cells have unknown incident history.');
    if (layer === 'satellite') notes.unshift(passId ?
      (satellite ? `${satellite.source} · ${time(satellite.data_timestamp)} IST. Gray cells lack adequate observation coverage.` : 'Satellite observation coverage is unavailable for this selection.')
      : 'OPERA detections of at least 5% temporary water divided by the number of adequately observed passes. Unknown coverage is gray.');
    if (risk) notes.push(`Cells outside the ${risks[risk].name.toLowerCase()} risk filter are dimmed.`);
    if (ward) notes.push(`Cells outside ward ${ward} are dimmed.`);
    el('map-message').textContent = notes.join(' ');
  }

  function repaint() {
    hover.remove();
    geo?.setStyle(feature => style(feature as Cell));
    legend();
    message();
  }

  function details() {
    const panel = el('cell-detail');
    if (active) {
      const cellId = active.properties.cell_id;
      const open = new Set(Array.from(panel.querySelectorAll<HTMLDetailsElement>('details[open]'), item => item.dataset.detail));
      const focused = (document.activeElement?.closest('details') as HTMLDetailsElement | null)?.dataset.detail;
      panel.innerHTML = cellDetails(active, predictions.get(cellId), forecast.result, evidence?.[cellId], forecast.options?.prediction_target);
      panel.querySelectorAll<HTMLDetailsElement>('details').forEach(item => {
        item.open = open.has(item.dataset.detail);
        if (focused && item.dataset.detail === focused) item.querySelector('summary')?.focus({ preventScroll: true });
      });
      el('clear-cell').onclick = () => {
        active = undefined;
        highlight?.remove();
        el<HTMLInputElement>('cell-id').value = '';
        details();
        el('cell-id').focus({ preventScroll: true });
      };
    } else {
      panel.innerHTML = inspectorIdle(forecast.result, grid);
      panel.querySelectorAll<HTMLButtonElement>('[data-grid]').forEach(button => {
        button.onclick = () => { const cell = cells.get(button.dataset.grid!); if (cell) select(cell, true); };
      });
    }
  }

  async function loadEvidence() {
    try {
      const response = await resource<{ cells: Record<string, History> }>('/history/cells');
      if (!destroyed) {
        evidence = response.cells;
        details();
        repaint();
      }
    } catch (error) {
      if (!destroyed && layer === 'satellite' && !passId) {
        layerError = (error as Error).message;
        message();
      }
    }
  }

  function select(cell: Cell, center = false, reveal = true) {
    if (active !== cell) el('cell-detail').replaceChildren();
    active = cell;
    const p = cell.properties;
    el<HTMLInputElement>('cell-id').value = p.cell_id;
    el('cell-error').hidden = true;
    highlight?.remove();
    highlight = L.geoJSON(cell, { pane: 'spotlight', interactive: false,
      style: { color: '#eaf9ff', weight: 2.5, fill: false } }).addTo(map);
    if (center) map.setView([p.latitude, p.longitude], Math.max(13, map.getZoom()), { animate: false });
    details();
    if (reveal && mobile.matches) el('inspector').scrollIntoView({ block: 'start' });
    if (!evidence && !predictions.has(p.cell_id)) void loadEvidence();
  }

  function incidentMarkers() {
    incidents.clearLayers();
    if (!events) return;
    const filtered = events.incidents.filter(item => (!eventId || item.event_id === eventId) && (!eventDate || item.date === eventDate));
    const bySite = new Map<string, typeof filtered>();
    for (const item of filtered) bySite.set(item.site_id, [...(bySite.get(item.site_id) ?? []), item]);
    const sites = eventId || eventDate ? events.locations.filter(site => bySite.has(site.site_id)) : events.locations;
    const note = el('history-map-note');
    if (note) {
      note.innerHTML = `<h3>${eventDate ? html(eventDate) : 'Historical scope'}</h3><p>${fmt(filtered.length, '', 0)}
        dated waterlogging ${filtered.length === 1 ? 'report' : 'reports'}</p>
        ${filtered.map(item => `<button type="button" data-history-cell="${html(item.cell_id)}">${html(item.name)}</button>`).join('')}`;
      note.querySelectorAll<HTMLButtonElement>('[data-history-cell]').forEach(button => {
        button.onclick = () => { const cell = cells.get(button.dataset.historyCell!); if (cell) select(cell, true); };
      });
    }
    for (const site of sites) {
      const reports = bySite.get(site.site_id);
      const color = reports?.length ? '#f66c98' : '#80b8e7';
      const marker = L.circleMarker([site.lat, site.lon], { radius: reports?.length ? 6 : 4, color: '#fff',
        weight: 1, fillColor: color, fillOpacity: .95 }).addTo(incidents);
      marker.bindTooltip(`${html(site.name)}<br>${reports?.length ? html(reports.map(item => item.date).join(', ')) : 'BMC registered location'}`);
      marker.on('click', () => {
        const cell = cells.get(site.cell_id);
        if (cell) select(cell);
      });
    }
  }

  async function changeLayer() {
    const run = ++renderId;
    layerError = '';
    satellite = undefined;
    incidents.clearLayers();
    el('satellite-control').hidden = layer !== 'satellite';
    repaint();
    try {
      if (layer === 'incidents' || layer === 'satellite') {
        events ??= await resource<Events>('/history/events');
        if (destroyed || run !== renderId) return;
        if (layer === 'incidents') incidentMarkers();
        else {
          el('satellite-pass').innerHTML = option('', 'All OPERA overpasses', passId) + events.passes.map(pass =>
            option(`${pass.product}:${pass.pass_id}`, `${pass.product.toUpperCase()} · ${time(pass.observed_at)} IST · ${pass.cells_with_coverage} cells`, passId)).join('');
          if (passId) {
            const pass = events.passes.find(item => `${item.product}:${item.pass_id}` === passId);
            if (!pass) throw new Error('Unknown archived satellite pass.');
            const result = await resource<SatelliteLayer>(`/history/satellite/${pass.product}?pass=${encodeURIComponent(pass.pass_id)}`);
            if (!destroyed && run === renderId) satellite = result;
          } else if (!forecast.result && !evidence) await loadEvidence();
        }
      }
    } catch (error) {
      if (!destroyed && run === renderId) layerError = (error as Error).message;
    } finally {
      if (!destroyed && run === renderId) {
        const note = el('history-map-note');
        if (note && layer !== 'incidents') note.innerHTML = layer === 'satellite' && satellite ?
          `<h3>Archived satellite overpass</h3><p>${html(satellite.source)} · ${time(satellite.data_timestamp)} IST</p>
          <p>${fmt(Object.keys(satellite.values).length, '', 0)} cells with fraction values</p>` :
          '<h3>Map evidence</h3><p>No mapped observations for this selection.</p>';
        repaint();
      }
    }
  }

  async function infrastructureChange(input: HTMLInputElement) {
    if (input.value === 'basemap') {
      if (input.checked) toggleBasemap.addTo(map);
      else toggleBasemap.remove();
      overlayMessages.delete('basemap');
      message();
      return;
    }
    const key = input.value as Infrastructure;
    if (!input.checked) {
      overlays.get(key)?.remove();
      overlayMessages.delete(key);
      legend();
      message();
      return;
    }
    try {
      if (!overlays.has(key)) {
        overlayMessages.set(key, `Loading ${infrastructure[key].toLowerCase()}…`);
        message();
        const data = await resource<Vector>(`/layers/${key}`);
        if (destroyed || !input.checked) return;
        if (!overlays.has(key)) {
          const lines = key === 'wards' ? { color: overlayColors[key], weight: 1.35, fill: false, dashArray: '5 4' }
            : { color: overlayColors[key], weight: 1.15 };
          const style: L.PathOptions = { ...lines, renderer: topology };
          overlays.set(key, L.geoJSON(data, { pane: 'infrastructure', interactive: false, style,
            pointToLayer: (_, coordinates) => L.circleMarker(coordinates, { pane: 'infrastructure', renderer: topology,
              interactive: false, radius: 2, stroke: false, fillColor: overlayColors[key], fillOpacity: .8 }),
          }));
        }
      }
      overlays.get(key)?.addTo(map);
      overlayMessages.set(key, `${infrastructure[key]} · ${fmt(overlays.get(key)?.getLayers().length, '', 0)} features.`);
    } catch (error) {
      if (!destroyed && input.checked) overlayMessages.set(key, `${infrastructure[key]} unavailable. ${(error as Error).message}`);
    } finally {
      if (!destroyed) { legend(); message(); }
    }
  }

  const fit = () => { if (geo) map.fitBounds(geo.getBounds(), { padding: [14, 14], animate: false }); };
  const fullscreen = el<HTMLButtonElement>('fullscreen-map');
  const screen = el('map-presentation');
  const expand = (enabled: boolean) => {
    screen.classList.toggle('expanded-map', enabled);
    app.classList.toggle('presenting', enabled);
    app.dispatchEvent(new Event('presentationchange'));
    fullscreen.setAttribute('aria-pressed', String(enabled));
    fullscreen.setAttribute('aria-label', enabled ? 'Exit expanded map' : 'Expand map workspace');
    fullscreen.title = fullscreen.getAttribute('aria-label')!;
    fullscreen.innerHTML = icon(enabled ? 'close' : 'expand');
    if (enabled) screen.scrollIntoView({ block: 'start' });
  };
  fullscreen.onclick = () => expand(!screen.classList.contains('expanded-map'));
  const escapeFullscreen = (event: KeyboardEvent) => {
    const menu = el<HTMLDetailsElement>('layer-disclosure');
    if (event.key === 'Escape' && menu?.open) {
      menu.open = false;
      menu.querySelector('summary')?.focus();
      event.preventDefault();
    } else if (event.key === 'Escape' && screen.classList.contains('expanded-map')) {
      expand(false);
      fullscreen.focus();
    }
  };
  document.addEventListener('keydown', escapeFullscreen);
  const closeMenu = (event: MouseEvent) => {
    const menu = el<HTMLDetailsElement>('layer-disclosure');
    if (menu?.open && !menu.contains(event.target as Node)) menu.open = false;
  };
  document.addEventListener('click', closeMenu);
  const sizeMap = new ResizeObserver(() => { if (!destroyed) map.invalidateSize(); });
  sizeMap.observe(mapNode);
  map.on('moveend', () => {
    const center = map.getCenter();
    el('map-coordinates').textContent = `${center.lat.toFixed(3)}° N · ${center.lng.toFixed(3)}° E`;
  });
  el('reset-map').onclick = fit;
  el<HTMLSelectElement>('map-layer').onchange = event => {
    layer = (event.target as HTMLSelectElement).value as Layer;
    void changeLayer();
  };
  el<HTMLSelectElement>('map-risk').onchange = event => {
    risk = (event.target as HTMLSelectElement).value as Risk | '';
    updateDistribution();
    repaint();
  };
  el<HTMLSelectElement>('map-ward').onchange = event => {
    ward = (event.target as HTMLSelectElement).value;
    repaint();
  };
  const opacityInput = el<HTMLInputElement>('map-opacity');
  opacityInput.value = String(opacity * 100);
  const updateOpacity = () => {
    opacity = Number(opacityInput.value) / 100;
    el('opacity-value').textContent = `${opacityInput.value}%`;
    sessionStorage.setItem(opacityKey, opacityInput.value);
    repaint();
  };
  opacityInput.oninput = updateOpacity;
  el<HTMLSelectElement>('satellite-pass').onchange = event => {
    passId = (event.target as HTMLSelectElement).value;
    void changeLayer();
  };
  const inputs = Array.from(el('overlays').querySelectorAll<HTMLInputElement>('input'));
  inputs.forEach(input => input.onchange = () => void infrastructureChange(input));
  let loadedTiles = 0;
  toggleBasemap.on('loading', () => { loadedTiles = 0; overlayMessages.delete('basemap'); });
  toggleBasemap.on('tileload', () => {
    loadedTiles += 1;
    if (!mapNode.classList.contains('has-street-tiles')) setBasemapAvailability(true);
  });
  toggleBasemap.on('load', () => {
    if (!loadedTiles && !mapNode.querySelector('.leaflet-tile-loaded')) {
      if (mapNode.classList.contains('has-street-tiles')) setBasemapAvailability(false);
      overlayMessages.set('basemap', 'Street tiles unavailable · showing local geography.');
    }
    message();
  });
  toggleBasemap.on('remove', () => {
    if (mapNode.classList.contains('has-street-tiles')) setBasemapAvailability(false);
  });
  el<HTMLFormElement>('cell-search').onsubmit = event => {
    event.preventDefault();
    const cell = cells.get(el<HTMLInputElement>('cell-id').value.trim().toUpperCase());
    if (cell) select(cell, true);
    else el('cell-error').hidden = false;
  };

  const unsubscribeControls = overview ? mountControls(el('map-inputs')) : () => {};
  function updateDistribution() {
    screen.querySelectorAll<HTMLButtonElement>('[data-risk]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.risk === risk));
      button.onclick = () => {
        const riskSelect = el<HTMLSelectElement>('map-risk');
        riskSelect.value = risk === button.dataset.risk ? '' : button.dataset.risk!;
        el<HTMLSelectElement>('map-layer').value = 'probability';
        if (layer !== 'probability') { layer = 'probability'; void changeLayer(); }
        riskSelect.dispatchEvent(new Event('change'));
        el('map-card').scrollIntoView({ block: 'start' });
      };
    });
  }
  let last: Forecast | undefined;
  let lastCurrent: CurrentRainfall | undefined;
  const unsubscribe = forecast.subscribe(() => {
    if (overview) {
      el('forecast-status').innerHTML = forecastStatus();
      if (!el('stats').hasChildNodes() || last !== forecast.result) el('stats').innerHTML = forecastStats(forecast.result, grid);
    }
    if (last === forecast.result && lastCurrent === forecast.current) return;
    last = forecast.result;
    lastCurrent = forecast.current;
    predictions = new Map((last?.predictions ?? []).map(row => [row.grid_id, row]));
    if (overview) {
      el('map-analytics').innerHTML = last ? distributionPanel(last, true) + rainfallPanel(last) : lastCurrent ? currentPanel(lastCurrent) : '';
      updateDistribution();
    }
    details();
    repaint();
    if (!forecast.pending && !forecast.result && !evidence && (active || (layer === 'satellite' && !passId))) void loadEvidence();
  });

  void resource<Grid>('/layers/grid').then(data => {
    if (destroyed) return;
    grid = data;
    for (const cell of data.features) cells.set(cell.properties.cell_id, cell);
    geo = L.geoJSON(data, {
      style: feature => style(feature as Cell),
      onEachFeature(feature, shape) {
        const cell = feature as Cell;
        shape.on('click', () => select(cell));
        shape.on('mouseover', (event: L.LeafletMouseEvent) => {
          const value = reading(cell);
          const row = predictions.get(cell.properties.cell_id);
          const properties = cell.properties;
          const band = row?.risk_level ?? 'unavailable';
          const prediction = row?.flood_probability == null ? 'Prediction unavailable'
            : `${pct(row.flood_probability)} · ${risks[band].name} · ${classification(row.predicted_flood)}`;
          const shading = layer in range ? `<br>${html(mapLayers[layer])} · ${fmt(value, range[layer as keyof typeof range].unit)}` : '';
          hover.setLatLng(event.latlng).setContent(`<strong>${html(properties.cell_id)}</strong>
            ${properties.ward ? ` · Ward ${html(properties.ward)}` : ''}<br>${prediction}${shading}
            ${row?.target_timestamp ? `<br>Valid ${time(row.target_timestamp)} IST` : ''}`).addTo(map);
        });
        shape.on('mouseout', () => hover.remove());
      },
    }).addTo(map);
    mapNode.dataset.gridCount = String(data.features.length);
    el('map-meta').textContent = `${fmt(data.features.length, '', 0)} grid cells · 500 m nominal`;
    const wards = [...new Set(data.features.flatMap(cell => cell.properties.ward ?? []))].sort();
    el('map-ward').innerHTML = option('', 'All wards', '') + wards.map(item => option(item, item, '')).join('');
    const remembered = overview ? mapMemory.view : undefined;
    if (remembered && !params.has('layer')) map.setView(remembered.center, remembered.zoom);
    else fit();
    const cell = cells.get(params.get('cell') ?? (overview && !params.has('layer') ? mapMemory.selected ?? '' : ''));
    if (cell) select(cell, params.has('cell'), params.has('cell'));
    else details();
    if (layer === 'incidents') incidentMarkers();
    if (overview) el('stats').innerHTML = forecastStats(forecast.result, grid);
  }).catch(error => {
    if (!destroyed) { gridError = (error as Error).message; el('map-meta').textContent = 'Study geography unavailable'; message(); }
  });
  void import('./context/reference-water.json').then(({ default: data }) => {
    if (destroyed) return;
    const renderer = L.canvas({ pane: 'local-context' });
    L.geoJSON(data as Vector, { pane: 'local-context', interactive: false,
      style: () => ({ renderer, color: '#244968', weight: .9, fillColor: '#122b42', fillOpacity: .92 }) }).addTo(map);
    waterReference = true;
    if (!mapNode.classList.contains('has-street-tiles')) map.attributionControl.addAttribution(fallbackAttribution);
  }).catch(() => { /* The local study grid remains available as context. */ });
  const catalogJump = el('catalog-jump');
  if (catalogJump) catalogJump.onclick = event => {
    event.preventDefault();
    el('dataset-catalog').scrollIntoView({ block: 'start' });
    el('dataset-catalog').focus({ preventScroll: true });
  };
  updateOpacity();
  void changeLayer();
  inputs.filter(input => input.checked).forEach(input => void infrastructureChange(input));
  return () => {
    if (overview && grid && !params.has('layer')) {
      mapMemory.view = { center: map.getCenter(), zoom: map.getZoom() };
      mapMemory.selected = active?.properties.cell_id;
    }
    destroyed = true;
    app.classList.remove('presenting');
    app.dispatchEvent(new Event('presentationchange'));
    sizeMap.disconnect();
    stopSizing();
    unsubscribeControls();
    unsubscribe();
    document.removeEventListener('click', closeMenu);
    document.removeEventListener('keydown', escapeFullscreen);
    map.remove();
  };
}

