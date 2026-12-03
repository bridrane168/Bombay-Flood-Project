import {
  configurations, el, fields, fmt, heading, hour, html, modelName, option, resource, sourceLink, time, unavailable,
} from './data';
import type { Dataset, Evaluation, Events, Metric, RainInterval } from './data';
import { forecast, rainfallChart, stat } from './forecast';
import { icon } from './ui';

const cleanup = (controller: AbortController) => () => controller.abort();
const datesFor = (values: string[]) => [...new Set(values)].sort().reverse();

function mountResearchMap(container: HTMLElement, params: URLSearchParams, workspace: 'history' | 'explorer') {
  let mounted = true;
  let stop = () => {};
  container.innerHTML = '<p class="loading-state" role="status">Loading study map…</p>';
  void import('./map').then(({ mapPage }) => {
    if (mounted) stop = mapPage(container, params, workspace);
  }).catch(error => {
    if (mounted) container.textContent = `Study map unavailable. ${(error as Error).message}`;
  });
  return () => { mounted = false; stop(); };
}

export function historyPage(container: HTMLElement): () => void {
  container.innerHTML = `${heading('Historical events', 'Explore waterlogging reports, archived rainfall windows and satellite observations.')}
    <div class="history-layout">
      <section class="card evaluation history-timeline"><div class="panel-title"><h2>Evidence timeline</h2>${icon('history')}</div>
        <label class="standalone-label">Search reports or dates<input id="history-search" type="search" placeholder="Location, ward or date"></label>
        <div id="history-controls"></div><div id="history-timeline" aria-label="Evidence dates">Loading historical events…</div>
      </section>
      <div id="historical-map"></div>
    </div><div id="history-content"></div>`;
  const controller = new AbortController();
  let data: Events | undefined;
  let eventId = '', date = '', source = '', chosenPass = '', issue = '';
  let version = 0;
  let previous = '';
  let mapKey = '';
  let evidenceView: 'incidents' | 'satellite' | '' = '';
  let stopMap = () => {};
  const controls = el('history-controls');
  const content = el('history-content');
  const search = el<HTMLInputElement>('history-search');
  search.oninput = render;

  function render() {
    if (controller.signal.aborted || !data) return;
    const evidence = data;
    const allDates = datesFor([...evidence.incidents.map(row => row.date), ...evidence.passes.map(row => row.date)]);
    const query = search.value.trim().toLowerCase();
    const reports = evidence.incidents.filter(item => (!eventId || item.event_id === eventId) &&
      (!query || `${item.name} ${item.date} ${item.event_id} Ward ${item.ward ?? ''}`.toLowerCase().includes(query)));
    const eventDates = eventId ? datesFor(reports.map(item => item.date)) : allDates.filter(value =>
      !query || value.includes(query) || reports.some(item => item.date === value));
    if (!eventDates.includes(date)) date = eventDates.find(value => reports.some(row => row.date === value)) ?? eventDates[0] ?? '';
    const observations = reports.filter(item => item.date === date);
    const passes = evidence.passes.filter(item => item.date === date);
    const pass = passes.find(item => `${item.product}:${item.pass_id}` === chosenPass) ??
      [...passes].sort((a, b) => b.cells_with_coverage - a.cells_with_coverage)[0];
    chosenPass = pass ? `${pass.product}:${pass.pass_id}` : '';
    const archives = forecast.options?.rainfall_sources ?? [];
    if (!source) source = (archives.find(item => item.issues.some(row => row.date === date)) ?? archives[0])?.source ?? '';
    const issues = archives.find(item => item.source === source)?.issues.filter(item => item.date === date) ?? [];
    if (!issues.some(row => row.issue_utc === issue)) {
      issue = [...issues].sort((a, b) => b.cells_with_rainfall - a.cells_with_rainfall ||
        b.peak_native_hour_mm - a.peak_native_hour_mm)[0]?.issue_utc ?? '';
    }
    const key = JSON.stringify([eventId, date, source, chosenPass, issue, archives.length, query, evidenceView]);
    if (key === previous) return;
    previous = key;
    const eventIds = [...new Set(evidence.incidents.map(row => row.event_id))].sort().reverse();
    controls.innerHTML = `<div class="table-controls">
      <label>Event <select id="history-event">${option('', 'All events and passes', eventId)}
      ${eventIds.map(id => option(id, id, eventId)).join('')}</select></label>
      <label>Historical date <select id="history-date">${eventDates.map(value => option(value, value, date)).join('') ||
        option('', 'No dated evidence available', date)}</select></label>
      <label>Rainfall archive <select id="history-source">${archives.map(item => option(item.source, item.name, source)).join('') ||
        option('', 'Loading rainfall options', '')}</select></label>
    </div>`;
    el<HTMLSelectElement>('history-event').onchange = event => { eventId = (event.target as HTMLSelectElement).value; source = ''; render(); };
    el<HTMLSelectElement>('history-date').onchange = event => { date = (event.target as HTMLSelectElement).value; source = ''; render(); };
    el<HTMLSelectElement>('history-source').onchange = event => { source = (event.target as HTMLSelectElement).value; render(); };
    const incidentQuery = new URLSearchParams({ layer: 'incidents', event: eventId, date });
    const modeTabs = el('history-timeline');
    modeTabs.innerHTML = eventDates.map(value => {
      const dated = reports.filter(item => item.date === value).length;
      const scenes = evidence.passes.filter(item => item.date === value).length;
      return `<button type="button" data-date="${html(value)}" aria-pressed="${value === date}"><span class="timeline-dot"></span>
        <span><b class="mono">${html(value)}</b><small>${dated ? `${dated} ${dated === 1 ? 'report' : 'reports'}` : 'Satellite archive'}${scenes ? ` · ${scenes} ${scenes === 1 ? 'pass' : 'passes'}` : ''}</small></span>${icon('arrow', 14)}</button>`;
    }).join('') || '<p class="muted">No evidence matches your search.</p>';
    modeTabs.querySelectorAll<HTMLButtonElement>('[data-date]').forEach(button => {
      button.onclick = () => {
        date = button.dataset.date!;
        source = '';
        evidenceView = '';
        render();
        modeTabs.querySelector<HTMLButtonElement>(`[data-date="${date}"]`)?.focus({ preventScroll: true });
      };
    });
    const activeDate = modeTabs.querySelector<HTMLButtonElement>('[aria-pressed="true"]');
    if (activeDate) modeTabs.scrollTop = activeDate.offsetTop - activeDate.offsetHeight;
    const mapParams = observations.length && evidenceView !== 'satellite' ? incidentQuery : pass ?
      new URLSearchParams({ layer: 'satellite', pass: chosenPass }) :
      new URLSearchParams({ layer: 'grid' });
    if (mapKey !== mapParams.toString()) {
      stopMap();
      mapKey = mapParams.toString();
      stopMap = mountResearchMap(el('historical-map'), mapParams, 'history');
    }
    content.innerHTML = `<div class="evaluation-grid">
      <article class="card evaluation"><div class="panel-title"><h2>Recorded waterlogging locations</h2><span class="muted mono">${html(date)}</span></div>
        ${observations.length ? `<ul class="plain-list">${observations.map(row => `<li><strong>${html(row.name)}</strong>
          <a href="#map?cell=${encodeURIComponent(row.cell_id)}&${incidentQuery}">${html(row.cell_id)}</a>
          <small>${html(row.geocoding)} · ${sourceLink(row.source, 'Report source')}</small></li>`).join('')}</ul>
          <button id="show-reports-map" type="button">Show reports on map</button>` :
          '<p>No dated reports are available for this selection. Incident occurrence is unknown.</p>'}
      </article>
      <article class="card evaluation"><h2>Historical satellite observations</h2>
        ${pass ? `<label class="standalone-label">Satellite overpass <select id="history-pass">${passes.map(item => option(
          `${item.product}:${item.pass_id}`, `${item.product.toUpperCase()} · ${hour(item.observed_at)} IST`, chosenPass)).join('')}</select></label>
          <dl class="info-list"><div><dt>Source</dt><dd>${html(pass.source)}</dd></div>
          <div><dt>Observation</dt><dd>${time(pass.observed_at)} IST</dd></div>
          <div><dt>Publication</dt><dd>${pass.published_utc ? `${time(pass.published_utc)} IST` : unavailable}</dd></div>
          <div><dt>Cells with valid coverage</dt><dd>${fmt(pass.cells_with_coverage)}</dd></div>
          <div><dt>Cells with detections</dt><dd>${pass.cells_with_coverage ? fmt(pass.cells_with_detection) : unavailable}</dd></div></dl>
          <button id="show-satellite-map" type="button">Show overpass on map</button>`
          : '<p>No archived satellite observations are available for this date.</p>'}
      </article>
      <article class="card evaluation"><h2>Historical rainfall</h2><div id="event-rainfall" aria-live="polite"></div></article>
      <article class="card evaluation"><h2>Historical ML replay</h2>
        <p>Run the selected fitted model with three preceding archived rainfall hours. The issue and target times differ by 60 minutes.</p>
        ${issues.length ? `<label class="standalone-label">Replay issue time (IST) <select id="history-issue">${issues.map(row =>
          option(row.issue_utc, `${hour(row.issue_utc)} · ${fmt(row.cells_with_rainfall)} cells with rain`, issue)).join('')}</select></label>
          <button type="button" class="primary" id="history-replay">${icon('play', 14)} Run historical replay</button>`
          : '<p>The selected archive has no usable three-hour window on this date.</p>'}
      </article>
    </div>`;
    const showReports = el('show-reports-map');
    if (showReports) showReports.onclick = () => { evidenceView = 'incidents'; render(); el('historical-map').scrollIntoView({ block: 'start' }); };
    const showSatellite = el('show-satellite-map');
    if (showSatellite) showSatellite.onclick = () => { evidenceView = 'satellite'; render(); el('historical-map').scrollIntoView({ block: 'start' }); };
    const passControl = el<HTMLSelectElement>('history-pass');
    if (passControl) passControl.onchange = () => { chosenPass = passControl.value; render(); };
    const replayControl = el<HTMLSelectElement>('history-issue');
    if (replayControl) replayControl.onchange = () => { issue = replayControl.value; };
    const replayButton = el<HTMLButtonElement>('history-replay');
    if (replayButton) replayButton.onclick = () => {
      forecast.replay(source, date, issue);
      location.hash = 'forecast';
    };
    const run = ++version;
    const rain = el('event-rainfall');
    rain.textContent = source && date ? 'Loading archived rainfall…' : 'Select an available rainfall archive and date.';
    if (source && date) {
      const query = new URLSearchParams({ source, date });
      void resource<{ name: string; native_resolution_deg: number; hourly: RainInterval[] }>(`/rainfall/history?${query}`).then(result => {
        if (controller.signal.aborted || run !== version) return;
        rain.innerHTML = `<p>${html(result.name)} · ${result.native_resolution_deg}° native pixels. Bars show the median available native-pixel depth.
          The archive may cover only part of the selected date.</p>`
          + (result.hourly.length ? rainfallChart(result.hourly, false) : '<p>No hourly rainfall is available for this date.</p>');
      }).catch(error => {
        if (!controller.signal.aborted && run === version) rain.textContent = (error as Error).message;
      });
    }
  }

  const unsubscribe = forecast.subscribe(render);
  void resource<Events>('/history/events').then(result => { data = result; render(); }).catch(error => {
    if (!controller.signal.aborted) controls.textContent = (error as Error).message;
  });
  return () => { controller.abort(); unsubscribe(); stopMap(); };
}

const metricFields = [
  ['precision', 'Precision'], ['recall', 'Recall'], ['f1', 'F1-score'], ['average_precision', 'Average precision'],
  ['roc_auc', 'ROC-AUC'], ['balanced_accuracy', 'Balanced accuracy'], ['brier', 'Brier score'], ['iou', 'IoU'],
] as const satisfies readonly [keyof Metric, string][];
const metrics = (value: number | null | undefined) => value == null ? unavailable : value.toFixed(4);
const featureNames = new Map<string, string>(Object.values(fields).flatMap(group =>
  group.map(([key, name]): [string, string] => [key, name])));

interface PrecisionRecall {
  run: string;
  prevalence: number;
  curves: Record<string, number[][]>;
}

const recallX = (value: number) => 46 + value * 356;
const precisionY = (value: number) => 188 - value * 166;

function precisionRecallChart(points: number[][], prevalence: number, averagePrecision: number | null): string {
  const ticks = [0, .25, .5, .75, 1];
  return `<figure class="pr-chart"><svg viewBox="0 0 422 226" role="img" aria-label="Held-out precision–recall curve, average precision ${metrics(averagePrecision)}">
    ${ticks.map(tick => `<line x1="46" x2="402" y1="${precisionY(tick)}" y2="${precisionY(tick)}" class="plot-grid"/>
      <text x="38" y="${precisionY(tick) + 4}" text-anchor="end">${tick}</text>
      <text x="${recallX(tick)}" y="207" text-anchor="middle">${tick}</text>`).join('')}
    <text x="46" y="12">Precision</text><text x="402" y="222" text-anchor="end">Recall</text>
    <line x1="46" x2="402" y1="${precisionY(prevalence)}" y2="${precisionY(prevalence)}" class="plot-baseline"/>
    <polyline points="${points.map(([recall, precision]) => `${recallX(recall)},${precisionY(precision)}`).join(' ')}" class="plot-curve"/>
    <g class="plot-cursor" visibility="hidden" aria-hidden="true">
      <line y1="22" y2="188" class="plot-baseline"/><circle r="4"/>
      <text y="35" class="plot-value"></text>
    </g>
  </svg><figcaption><span>Average precision <b class="mono">${metrics(averagePrecision)}</b></span>
    <span><i aria-hidden="true"></i> Positive prevalence <b class="mono">${metrics(prevalence)}</b></span></figcaption></figure>`;
}

function bindPrecisionRecall(chart: HTMLElement, points: number[][]) {
  const svg = chart.querySelector('svg')!;
  const cursor = svg.querySelector('.plot-cursor')!;
  const guide = cursor.querySelector('line')!;
  const marker = cursor.querySelector('circle')!;
  const value = cursor.querySelector('text')!;
  svg.onpointermove = event => {
    const matrix = svg.getScreenCTM();
    if (!matrix) return;
    const position = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    if (position.x < 46 || position.x > 402 || position.y < 22 || position.y > 188) {
      cursor.setAttribute('visibility', 'hidden');
      return;
    }
    const target = (position.x - 46) / 356;
    const [recall, precision] = points.reduce((previous, next) =>
      Math.abs(next[0] - target) < Math.abs(previous[0] - target) ? next : previous);
    const x = recallX(recall);
    marker.setAttribute('cx', String(x));
    marker.setAttribute('cy', String(precisionY(precision)));
    guide.setAttribute('x1', String(x));
    guide.setAttribute('x2', String(x));
    value.setAttribute('x', String(x > 225 ? x - 8 : x + 8));
    value.setAttribute('text-anchor', x > 225 ? 'end' : 'start');
    value.textContent = `Recall ${recall.toFixed(3)} · Precision ${precision.toFixed(3)}`;
    cursor.setAttribute('visibility', 'visible');
  };
  svg.onpointerleave = () => cursor.setAttribute('visibility', 'hidden');
}

export function analysisPage(container: HTMLElement): () => void {
  container.innerHTML = `${heading('Model analysis', 'Held-out evaluation against simulated shallow ponding, grouped by storm.')}
    <section id="model-content">Loading Phase 2 evaluation…</section>`;
  const controller = new AbortController();
  void resource<Evaluation>('/performance/phase2').then(report => {
    if (controller.signal.aborted) return;
    const models = Object.entries(report.models).sort(([, a], [, b]) => a.algorithm.localeCompare(b.algorithm) || a.configuration.localeCompare(b.configuration));
    const selected = report.models[report.selected];
    const proxy = report.satellite?.pooled_metrics;
    el('model-content').innerHTML = `<div class="stats analysis-stats">
      ${stat('Selected model', modelName(selected.algorithm, selected.configuration), configurations[selected.configuration], 'cpu')}
      ${stat('Held-out simulated samples', fmt(selected.test.n, '', 0), 'Across held-out storm groups', 'overview')}
      ${stat('Selected average precision', metrics(selected.test.average_precision), 'Held-out simulated targets', 'analysis')}
      </div>
      <article class="card evaluation spaced"><div class="panel-title"><h2>Held-out simulation metrics</h2><span class="muted">All ${models.length} fitted configurations</span></div>
      <div class="table-scroll" tabindex="0" aria-label="Scrollable model comparison table"><table class="metric-table"><thead><tr><th>Fitted model</th><th>Inputs</th>${metricFields.map(([, name]) =>
        `<th>${name}</th>`).join('')}</tr></thead><tbody>${models.map(([id, row]) =>
        `<tr ${id === report.selected ? 'class="selected-model"' : ''}><th scope="row"><button class="model-link" type="button" data-model="${html(id)}">
          ${modelName(row.algorithm, row.configuration)}</button>${id === report.selected ? '<small class="selected-badge">Selected Model</small>' : ''}</th>
        <td>${row.configuration}</td>${metricFields.map(([key]) => `<td>${metrics(row.test[key])}</td>`).join('')}</tr>`).join('')}</tbody></table></div></article>
      <div class="evaluation-grid">
        <article class="card evaluation" id="pr-panel"><div class="panel-title"><h2>Precision–recall</h2>${icon('analysis')}</div>
          <div id="pr-chart" class="muted">Loading held-out curve…</div></article>
        <article class="card evaluation"><h2>Average precision by feature set</h2>
        ${Object.entries(configurations).map(([config, label]) => `<h3>${config} · ${label}</h3>
          <div class="bars">${models.filter(([, row]) => row.configuration === config).map(([, row]) =>
            `<div><span>${modelName(row.algorithm, row.configuration)}</span>
            ${row.test.average_precision == null ? '<span></span>' :
              `<meter min="0" max="1" value="${row.test.average_precision}" aria-label="Average precision"></meter>`}
            <b>${metrics(row.test.average_precision)}</b></div>`).join('')}</div>`).join('')}</article>
        <article class="card evaluation model-detail-card"><h2>Model details and feature importance</h2>
          <label class="standalone-label">Inspect fitted model <select id="analysis-model">${models.map(([id, row]) =>
            option(id, modelName(row.algorithm, row.configuration), report.selected)).join('')}</select></label>
          <div id="model-detail"></div>
        </article>
      </div>
      <article class="card evaluation spaced"><h2>Research limitations and satellite comparison</h2>
        <p>Phase 1 found zero independently verified observations that satisfy the exact one-hour wet/dry label contract.
        ${proxy ? `The existing held-out OPERA proxy comparison had pooled average precision ${metrics(proxy.average_precision)}
          across ${fmt(proxy.n, '', 0)} cell observations from ${report.satellite?.passes.length} overpasses.` :
          'The saved Phase 2 satellite comparison is unavailable.'} Satellite coverage and shallow-water detection vary across Mumbai.</p>
        <p><a href="/documentation/phase1">Phase 1 evidence and coverage</a> · <a href="/documentation/phase2">Phase 2 evaluation and limitations</a></p>
      </article>`;
    const selector = el<HTMLSelectElement>('analysis-model');
    let curves: PrecisionRecall | undefined;
    let curvesLoaded = false;
    function renderCurve() {
      const chart = el('pr-chart');
      const points = curves?.run === report.run ? curves.curves[selector.value] : undefined;
      chart.innerHTML = points && curves ? precisionRecallChart(points, curves.prevalence, report.models[selector.value].test.average_precision)
        : curvesLoaded ? 'A saved curve is unavailable for this evaluation run.' : 'Loading held-out curve…';
      if (points?.length) bindPrecisionRecall(chart, points);
    }
    function details() {
      const model = report.models[selector.value];
      const matrix = model.test.confusion_matrix;
      const importance = Object.entries(model.internal_importance ?? {}).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
      const extent = Math.max(0.001, ...importance.map(([, value]) => Math.abs(value)));
      const permutation = model.permutation_importance_ap;
      el('model-detail').innerHTML = `<p>Classification threshold ${metrics(model.threshold)} · ${html(model.calibration.method)}</p>
        <p>Training features · ${html(model.features.map(key => featureNames.get(key) ?? key).join(', '))}</p>
        <div class="evaluation-grid model-details"><div><h3>Confusion matrix</h3>${matrix ? `<div class="table-scroll" tabindex="0" aria-label="Scrollable confusion matrix"><table class="confusion"><thead><tr><th>Simulated target</th>
          <th>Predicted no flood</th><th>Predicted flood</th></tr></thead><tbody>
          ${matrix.map((row, index) => `<tr><th scope="row">${index ? 'Flood' : 'No flood'}</th>
            ${row.map((value, col) => `<td class="${col === index ? 'matrix-diagonal' : ''}">${fmt(value, '', 0)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>` : `<p>${unavailable}</p>`}
        </div><div><h3>Feature importance</h3><p>${html(model.internal_importance_method)}. Bar lengths show magnitude.</p>
        <div class="bars">${importance.map(([key, value]) => `<div><span>${html(featureNames.get(key) ?? key)}</span>
          <meter min="0" max="${extent}" value="${Math.abs(value)}" aria-label="Importance magnitude"></meter><b>${metrics(value)}</b></div>`).join('')}</div>
        ${permutation ? `<details><summary>Permutation average-precision drops</summary><ul class="plain-list">
          ${Object.entries(permutation).sort((a, b) => b[1].mean - a[1].mean).map(([key, value]) =>
            `<li>${html(featureNames.get(key) ?? key)} <b>${metrics(value.mean)} ± ${metrics(value.std)}</b></li>`).join('')}</ul></details>` : ''}</div></div>`;
      renderCurve();
    }
    selector.onchange = details;
    el('model-content').querySelectorAll<HTMLButtonElement>('[data-model]').forEach(button => {
      button.onclick = () => { selector.value = button.dataset.model!; details(); selector.focus(); };
    });
    void import('./context/precision-recall.json').then(({ default: data }) => { curves = data; }).catch(() => {
      curves = undefined;
    }).finally(() => {
      curvesLoaded = true;
      if (!controller.signal.aborted) renderCurve();
    });
    details();
  }).catch(error => {
    if (!controller.signal.aborted) el('model-content').textContent = (error as Error).message;
  });
  return cleanup(controller);
}


export function datasetsPage(container: HTMLElement, params: URLSearchParams): () => void {
  container.innerHTML = `${heading('Data explorer', 'Inspect the study grid, terrain, infrastructure and historical evidence.')}
    <div id="explorer-map"></div>
    <section class="spaced catalog" aria-labelledby="dataset-catalog">
      <div class="panel-title"><h2 id="dataset-catalog" tabindex="-1">Dataset catalog</h2><span id="dataset-count" class="muted"></span></div>
      <label class="standalone-label">Find a dataset <input id="dataset-search" type="search" placeholder="Name, source or purpose"></label>
      <div id="dataset-list" class="dataset-list" aria-live="polite">Loading dataset information…</div>
    </section>`;
  const stopMap = mountResearchMap(el('explorer-map'), params, 'explorer');
  const controller = new AbortController();
  void resource<{ datasets: Dataset[] }>('/datasets').then(result => {
    if (controller.signal.aborted) return;
    const search = el<HTMLInputElement>('dataset-search');
    function render() {
      const query = search.value.trim().toLowerCase();
      const datasets = result.datasets.filter(dataset => [dataset.name, dataset.source, dataset.usage, dataset.provenance]
        .some(value => value.toLowerCase().includes(query)));
      el('dataset-count').textContent = `${datasets.length} / ${result.datasets.length} sources`;
      el('dataset-list').innerHTML = datasets.map(dataset => `<article class="card evaluation"><div class="panel-title">
        <h3>${html(dataset.name)}</h3>${icon('layers', 14)}</div>
        <p>${html(dataset.description)}</p><dl class="info-list">
        <div><dt>Source</dt><dd>${sourceLink(dataset.url, dataset.source)}</dd></div>
        <div><dt>Spatial resolution</dt><dd>${html(dataset.spatial)}</dd></div>
        <div><dt>Temporal resolution</dt><dd>${html(dataset.temporal)}</dd></div>
        <div><dt>Project use</dt><dd>${html(dataset.usage)}</dd></div>
        <div><dt>Provenance</dt><dd>${html(dataset.provenance)}</dd></div>
        <div><dt>Availability</dt><dd>${html(dataset.status)}</dd></div></dl></article>`).join('')
        || '<p class="muted">No datasets match this search.</p>';
    }
    search.oninput = render;
    render();
  }).catch(error => { if (!controller.signal.aborted) el('dataset-list').textContent = (error as Error).message; });
  return () => { controller.abort(); stopMap(); };
}

export function projectPage(container: HTMLElement): () => void {
  container.innerHTML = `${heading('Project information', 'Mumbai Urban Flood Nowcasting using Machine Learning')}
    <section class="card evaluation project-intro"><div class="panel-title"><h2>Simulation-trained ML research prototype</h2>${icon('target', 20)}</div>
      <p>Heavy rainfall can create localized ponding in Mumbai. This undergraduate project combines recent hourly rainfall with the city’s
        terrain, drainage and land cover to estimate where shallow ponding may occur on a nominal 500 m grid one hour later.</p>
      <p>The simulated target requires at least 2 cm of water depth across at least 5% of modeled eligible land at the target time.</p>
    </section>
    <div id="project-stats" class="stats project-stats"></div>
    <section class="card evaluation spaced architecture"><div class="panel-title"><h2>System architecture</h2>${icon('layers')}</div>
      <div class="pipeline"><section><h3>Offline training</h3><ol class="workflow">
        <li>Real rainfall and geography</li><li>Hydrological simulation</li><li>One-hour training labels</li>
        <li>Supervised ML training</li><li>Fitted model artifacts</li></ol></section>
      <section><h3>Runtime inference</h3><ol class="workflow">
        <li>Rainfall and fitted model selection</li><li>Flask probability and threshold inference</li>
        <li>Interactive Mumbai grid map</li></ol></section></div>
      <p class="muted">Hydrological simulation runs offline to generate training labels. Flask serves predictions from the fitted and calibrated model artifacts.</p>
    </section>
    <div class="evaluation-grid"><article class="card evaluation"><h2>Inputs and configurations</h2>
      <dl class="info-list">
        <div><dt>Rainfall</dt><dd>Three completed hourly depths, accumulated rainfall, peak intensity and latest hourly change.</dd></div>
        <div><dt>Geography</dt><dd>Terrain, mapped drainage and land cover summarized on the ward-clipped grid.</dd></div>
        <div><dt>Algorithms</dt><dd>Logistic Regression, Random Forest and XGBoost.</dd></div>
        ${Object.entries(configurations).map(([label, value]) => `<div><dt>Configuration ${label}</dt><dd>${value}</dd></div>`).join('')}
        <div><dt>Evidence</dt><dd>Waterlogging reports and satellite water detections provide historical context.</dd></div>
      </dl><a href="#layers">Explore the dataset catalog ${icon('arrow', 14)}</a>
    </article><article class="card evaluation"><h2>Research scope</h2>
      <ul class="scope-list"><li>Evaluation compares model scores with simulated targets from held-out storms. Phase 1 found zero independently verified observations matching the one-hour target.</li>
        <li>Rainfall pixels are coarser than the study grid. Report and satellite coverage vary by date and location.</li>
        <li>The offline simulation omits explicit sewer conveyance, tides and changes in infrastructure conditions.</li>
        <li>Current Rainfall displays provider compatibility and freshness. Historical Replay and Custom Rainfall Scenario run fitted model inference with available inputs.</li></ul>
      <a href="#analysis">Open model analysis ${icon('arrow', 14)}</a>
    </article></div>
    <section class="card evaluation spaced"><h2>Research documentation</h2><div class="project-links">
      <a href="/documentation/phase1">Evidence and coverage ${icon('external', 14)}</a>
      <a href="/documentation/phase2">Training and evaluation ${icon('external', 14)}</a>
      <a href="/documentation/phase3">Application and inference ${icon('external', 14)}</a>
      <a href="/documentation/phase4">Final verification ${icon('external', 14)}</a>
    </div></section>`;
  let mounted = true;
  void resource<{ total_cells: number; eligible_cells: number; forecast_horizon_minutes: number }>('/system').then(system => {
    if (!mounted) return;
    el('project-stats').innerHTML = stat('Study grid', fmt(system.total_cells, '', 0), 'Ward-clipped cells', 'map') +
      stat('Prediction eligible', fmt(system.eligible_cells, '', 0), `${fmt(system.total_cells - system.eligible_cells, '', 0)} excluded cells`, 'focus') +
      stat('Model horizon', `+${system.forecast_horizon_minutes} min`, 'From rainfall issue time', 'clock');
  }).catch(() => { if (mounted) el('project-stats').hidden = true; });
  return () => { mounted = false; };
}


