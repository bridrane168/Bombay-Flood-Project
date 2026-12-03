import {
  algorithms, api, availability, configurations, el, fmt, heading, hour, html, modelName, modes, option, pct, resource,
  riskLevels, risks, riskToken, time, unavailable, words,
} from './data';
import type {
  Algorithm, Configuration, CurrentRainfall, Forecast, Grid, Mode, Options, Prediction, RainInterval, ReplayIssue, Risk,
} from './data';
import { icon } from './ui';
import type { Icon } from './ui';

const istInput = () => {
  const now = new Date();
  const utcHour = Math.floor(now.getTime() / 3_600_000) * 3_600_000;
  return new Date(utcHour + 330 * 60_000).toISOString().slice(0, 16);
};

function bestIssue(issues: ReplayIssue[]): ReplayIssue | undefined {
  return issues.reduce<ReplayIssue | undefined>((best, item) => {
    if (!best || item.cells_with_rainfall > best.cells_with_rainfall) return item;
    if (item.cells_with_rainfall === best.cells_with_rainfall && item.peak_native_hour_mm > best.peak_native_hour_mm) return item;
    return best;
  }, undefined);
}

class ForecastState {
  options?: Options;
  mode: Mode = 'historical';
  algorithm: Algorithm = 'random_forest';
  configuration: Configuration = 'C';
  source = '';
  date = '';
  issue = '';
  draftIssue = istInput();
  draftDepths = ['0', '0', '0'];
  result?: Forecast;
  current?: CurrentRainfall;
  error = '';
  optionsError = '';
  pending = true;
  applied = '';
  private request?: AbortController;
  private listeners = new Set<() => void>();

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    listener();
    return () => this.listeners.delete(listener);
  }

  notify() { this.listeners.forEach(listener => listener()); }

  get signature() {
    const inputs = this.mode === 'historical' ? [this.source, this.issue] : [this.draftIssue, ...this.draftDepths];
    return this.mode === 'current' ? this.mode : JSON.stringify([this.mode, this.algorithm, this.configuration, ...inputs]);
  }

  async initialize() {
    this.optionsError = '';
    try {
      this.options = await resource<Options>('/predictions/options');
      const model = this.options.model_options.find(item => item.model_id === this.options?.selected_model);
      if (model) {
        this.algorithm = model.algorithm;
        this.configuration = model.configuration;
      }
      const replay = this.options.default_historical;
      if (replay) {
        this.source = replay.source;
        this.date = replay.date;
        this.issue = replay.issue_utc;
      }
      await this.refresh();
    } catch (error) {
      this.optionsError = (error as Error).message;
      this.pending = false;
      this.notify();
    }
  }

  get archive() { return this.options?.rainfall_sources.find(item => item.source === this.source); }

  changeArchive(source: string) {
    this.source = source;
    const issues = this.archive?.issues ?? [];
    const match = bestIssue(issues.filter(item => item.date === this.date)) ?? bestIssue(issues);
    this.date = match?.date ?? '';
    this.issue = match?.issue_utc ?? '';
    this.notify();
  }

  chooseReplay(source: string, date: string, issue?: string) {
    this.mode = 'historical';
    this.source = source;
    this.date = date;
    this.issue = issue ?? bestIssue(this.archive?.issues.filter(item => item.date === date) ?? [])?.issue_utc ?? '';
    this.notify();
  }

  replay(source: string, date: string, issue?: string) {
    this.chooseReplay(source, date, issue);
    void this.refresh(true);
  }

  async refresh(replacePending = false) {
    if (this.pending && this.request && !replacePending) return;
    this.request?.abort();
    const request = new AbortController();
    this.request = request;
    const signature = this.signature;
    if (this.mode === 'current') this.result = undefined;
    else this.current = undefined;
    this.error = '';
    this.pending = true;
    this.notify();
    try {
      if (this.mode === 'current') {
        const current = await api<CurrentRainfall>('/rainfall/current', request.signal);
        if (!request.signal.aborted) { this.current = current; this.applied = signature; }
        return;
      }
      const model = `${this.algorithm}_${this.configuration}`;
      const query = new URLSearchParams({ mode: this.mode, model });
      if (this.mode === 'historical') {
        if (!this.source || !this.issue) throw new Error('Choose a source, date and issue time with three completed rainfall hours.');
        query.set('source', this.source);
        query.set('issue', this.issue);
      } else {
        query.set('issue', `${this.draftIssue}+05:30`);
        query.set('rain_mm', this.draftDepths.join(','));
      }
      const result = await api<Forecast>(`/predictions?${query}`, request.signal, true);
      if (!request.signal.aborted) { this.result = result; this.applied = signature; }
    } catch (error) {
      if (!request.signal.aborted) this.error = (error as Error).message;
    } finally {
      if (!request.signal.aborted) {
        this.pending = false;
        this.request = undefined;
        this.notify();
      }
    }
  }
}

export const forecast = new ForecastState();

export function mountResponsiveControls(disclosure: HTMLDetailsElement): () => void {
  const mobile = matchMedia('(max-width: 690px)');
  const size = () => { disclosure.open = !mobile.matches; };
  size();
  mobile.addEventListener('change', size);
  return () => mobile.removeEventListener('change', size);
}


export function mountControls(container: HTMLElement): () => void {
  let previous = '';
  return forecast.subscribe(() => {
    const sources = forecast.options?.rainfall_sources ?? [];
    const dates = [...new Set(forecast.archive?.issues.map(item => item.date) ?? [])].reverse();
    const issues = forecast.archive?.issues.filter(item => item.date === forecast.date) ?? [];
    const key = JSON.stringify([forecast.mode, forecast.algorithm, forecast.configuration, forecast.source,
      forecast.date, forecast.issue, Boolean(forecast.options), forecast.optionsError]);
    if (key !== previous) {
      previous = key;
      const focused = container.contains(document.activeElement) ? (document.activeElement as HTMLElement).id : '';
      container.innerHTML = `<form class="card forecast-controls" aria-label="Prediction inputs">
        <fieldset class="input-fields">
          <label class="mode-field">Rainfall mode <select id="input-mode">${Object.entries(modes).map(([value, label]) =>
            option(value, label, forecast.mode)).join('')}</select></label>
          ${forecast.mode === 'current' ? '<p class="provider-hint">Check whether a compatible rainfall feed can support inference.</p>' : `
            <label>Algorithm <select id="input-algorithm">${Object.entries(algorithms).map(([value, label]) =>
              option(value, label, forecast.algorithm)).join('')}</select></label>
            <label>Model inputs <select id="input-config" title="${html(configurations[forecast.configuration])}">${Object.entries(configurations).map(([value, label]) =>
              option(value, `${value} · ${label}`, forecast.configuration,
                !forecast.options?.model_options.some(item => item.algorithm === forecast.algorithm && item.configuration === value && item.available))).join('')}</select></label>`}
          ${forecast.mode === 'historical' ? `
            <label>Rainfall archive <select id="input-source">${sources.length ? sources.map(item =>
              option(item.source, item.name, forecast.source, !item.issues.length)).join('') : option('', 'No source available', '')}</select></label>
            <label>Historical date <select id="input-date">${dates.length ? dates.map(date => option(date, date, forecast.date)).join('')
              : option('', 'No date available', '')}</select></label>
            <label>Issue time (IST) <select id="input-issue">${issues.length ? issues.map(item => option(item.issue_utc,
              hour(item.issue_utc), forecast.issue)).join('') : option('', 'No issue time available', '')}</select></label>` :
            forecast.mode === 'scenario' ? `
            <label class="scenario-time">Scenario issue (IST) <input id="scenario-issue" type="datetime-local" required value="${html(forecast.draftIssue)}"></label>
            <div class="scenario-hours">${['Oldest hour', 'Middle hour', 'Latest hour'].map((label, index) =>
              `<label>${label} (mm)<input name="depth" type="number" min="0" step="any" required value="${html(forecast.draftDepths[index])}"></label>`).join('')}</div>` : ''}
          <button id="run-prediction" type="submit" class="primary"></button>
        </fieldset>
        ${forecast.optionsError ? `<p class="inline-error" role="alert">${html(forecast.optionsError)}</p>` : ''}
      </form>`;
      const form = container.querySelector('form')!;
      form.addEventListener('change', event => {
        const input = event.target as HTMLInputElement;
        switch (input.id) {
          case 'input-mode':
            forecast.mode = input.value as Mode;
            if (forecast.mode === 'current') void forecast.refresh();
            else forecast.notify();
            break;
          case 'input-algorithm':
            forecast.algorithm = input.value as Algorithm;
            if (!forecast.options?.model_options.some(item => item.algorithm === forecast.algorithm &&
              item.configuration === forecast.configuration && item.available)) {
              forecast.configuration = forecast.options?.model_options.find(item => item.algorithm === forecast.algorithm &&
                item.available)?.configuration ?? forecast.configuration;
            }
            forecast.notify();
            break;
          case 'input-config': forecast.configuration = input.value as Configuration; forecast.notify(); break;
          case 'input-source': forecast.changeArchive(input.value); break;
          case 'input-date': forecast.chooseReplay(forecast.source, input.value); break;
          case 'input-issue': forecast.chooseReplay(forecast.source, forecast.date, input.value); break;
        }
      });
      const depths = Array.from(form.querySelectorAll<HTMLInputElement>('input[name=depth]'));
      const timestamp = form.querySelector<HTMLInputElement>('#scenario-issue');
      form.addEventListener('input', () => {
        if (!timestamp) return;
        forecast.draftIssue = timestamp.value;
        forecast.draftDepths = depths.map(input => input.value);
        forecast.notify();
      });
      form.addEventListener('submit', event => {
        event.preventDefault();
        if (!forecast.options) void forecast.initialize();
        else void forecast.refresh();
      });
      if (focused) el(focused)?.focus({ preventScroll: true });
    }
    const button = el<HTMLButtonElement>('run-prediction');
    container.querySelector('fieldset')!.disabled = forecast.pending;
    button.disabled = forecast.pending || (forecast.mode === 'historical' && Boolean(forecast.options) && !forecast.issue);
    const label = forecast.pending ? (forecast.mode === 'current' ? 'Checking…' : 'Running…') : !forecast.options ? 'Retry connection'
      : forecast.mode === 'current' ? 'Check providers' : 'Run prediction';
    if (button.dataset.label !== label) {
      button.dataset.label = label;
      button.innerHTML = (forecast.pending ? '<span class="spinner" aria-hidden="true"></span>' : icon('play', 14)) + label;
    }
  });
}

export function forecastStatus(): string {
  const result = forecast.result;
  const pending = forecast.pending ? (forecast.mode === 'current' ? 'Checking current rainfall…' : 'Running trained model…') : '';
  if (forecast.current && forecast.mode === 'current') return `<strong>Current prediction unavailable</strong> ${html(forecast.current.detail)}`;
  if (!result) return `<strong>${pending || 'Prediction unavailable'}</strong> ${html(forecast.error || (pending ? '' : 'Choose rainfall inputs and run a prediction.'))}`;
  if (result.status === 'unavailable') return `<strong>${pending || 'Prediction unavailable'}</strong> ${html(forecast.error || result.detail)}`;
  const previous = forecast.pending || forecast.signature !== forecast.applied || Boolean(forecast.error);
  return `<strong>${previous ? 'Previous result' : modes[result.mode]}</strong>
    <span>${previous ? html(pending || forecast.error || 'Input changes pending') + ' · ' : ''}
    <span class="result-mode">${previous ? modes[result.mode] + ' · ' : ''}${html(modelName(result.algorithm, result.feature_configuration))} · </span>
    Issue <time datetime="${html(result.issue_time)}">${time(result.issue_time)}</time> →
    Valid <time datetime="${html(result.target_time)}">${time(result.target_time)}</time> IST</span>
    ${(result.scenario_warnings ?? []).map(warning => `<p class="scenario-warning">${html(warning)}</p>`).join('')}`;
}

export function stat(label: string, value: string | number, sub = '', glyph?: Icon, tone = ''): string {
  return `<article class="card stat ${tone}"><div class="stat-label">${glyph ? icon(glyph, 14) : ''}<span>${html(label)}</span></div>
    <strong>${html(value)}</strong>${sub ? `<small>${html(sub)}</small>` : ''}</article>`;
}

export function forecastStats(result: Forecast | undefined, grid?: Grid): string {
  const summary = result?.summary;
  const total = summary?.total_cells ?? grid?.features.length;
  const eligible = summary?.eligible_cells ?? grid?.features.filter(cell => cell.properties.eligibility === 'eligible').length;
  const count = (value: number | null | undefined) => value == null ? '—' : fmt(value, '', 0);
  const probability = summary?.max_probability;
  return [
    stat('Cells with predictions', count(summary?.available_cells), total == null ? 'Study grid coverage'
      : `of ${count(total)} grid cells`, 'overview'),
    stat('Predicted flooded', count(summary?.predicted_flooded_cells), result ? `Model cutoff ${pct(result.threshold)}` : 'Fitted model classification', 'drop'),
    stat('High / very high risk', count(summary?.high_risk_cells), 'Probability ≥50%', 'alert', 'stat-warm'),
    stat('Max probability', probability == null ? '—' : pct(probability), 'Across predicted cells', 'forecast'),
    stat('Forecast horizon', result ? `+${result.forecast_horizon_minutes} min` : '—', eligible == null ? 'After issue time'
      : `${count(eligible)} eligible cells`, 'clock'),
  ].join('');
}

export function rainfallChart(hourly: RainInterval[], hypothetical: boolean): string {
  const step = Math.max(1, Math.ceil(Math.max(...hourly.map(item => item.max_mm ?? item.median_mm ?? 0)) / 3));
  const max = step * 3;
  return `<div class="rain-chart" role="group" aria-label="Hourly rainfall in millimetres">
    <div class="rain-axis" aria-hidden="true"><small>${max}</small><small>${step * 2}</small><small>${step}</small><small>0 mm</small></div>
    <div class="rain-plot">${hourly.map(item => {
      const description = `${hour(item.start_utc)}–${hour(item.end_utc)} IST · ${fmt(item.median_mm, 'mm')}${hypothetical ? ''
        : ` median · ${fmt(item.max_mm, 'mm')} max · ${item.areas_with_rainfall}/${item.areas_requested} native pixels`}`;
      return `<div class="rain-column" tabindex="0" aria-label="${html(description)}"><span style="--depth:${(item.median_mm ?? 0) / max * 100}%"
        class="rain-bar ${item.median_mm == null ? 'missing' : ''}"></span><span class="chart-tip" aria-hidden="true">${html(description)}</span>
        <small>${hour(item.end_utc)}</small></div>`;
    }).join('')}</div></div>`;
}

export function rainfallPanel(result: Forecast): string {
  const rain = result.rainfall;
  const hypothetical = result.mode === 'scenario';
  const hourly = rain.hourly;
  const latest = hourly.at(-1)?.median_mm;
  const prior = hourly.at(-2)?.median_mm;
  const sum = hourly.length === 3 && hourly.every(item => item.median_mm != null)
    ? hourly.reduce((total, item) => total + item.median_mm!, 0) : null;
  const maxima = hourly.flatMap(item => item.max_mm == null ? [] : [item.max_mm]);
  const change = latest != null && prior != null ? latest - prior : null;
  return `<article class="card evaluation rainfall-panel">
    <div class="panel-title"><h2>${hypothetical ? 'Scenario rainfall' : 'Rainfall input'}</h2>${icon('cloud')}</div>
    <p>${html(rain.name)} · ${hypothetical ? 'User-defined citywide depths' : `${rain.native_resolution_deg}° native pixels · regional median`}</p>
    <div class="chart-metrics">${[
      ['Latest hour', fmt(latest, 'mm')], [hypothetical ? '3-hour total' : 'Sum of hourly medians', fmt(sum, 'mm')],
      ['Peak hourly depth', fmt(maxima.length ? Math.max(...maxima) : null, 'mm')],
      ['Hourly change', change == null ? unavailable : `${change > 0 ? '+' : ''}${fmt(change, 'mm')}`],
    ].map(([label, value]) => `<div><small>${label}</small><b>${value}</b></div>`).join('')}</div>
    ${rainfallChart(hourly, hypothetical)}
    <small class="muted">Window ended ${time(rain.measurement_end_utc)} IST${hypothetical ? '' : ' · historical delivery time unknown'}.</small>
  </article>`;
}

export function distributionPanel(result: Forecast, interactive = false): string {
  const { summary } = result;
  const detail = 'Probability bands group map colors. The fitted model cutoff determines the flood/no-flood classification.';
  return `<article class="card evaluation distribution">
    <div class="panel-title"><h2>Probability distribution</h2><span tabindex="0" title="${detail}" aria-label="${detail}">${icon('info')}</span></div>
    <p>${fmt(summary.total_cells, '', 0)} study cells · Model cutoff ${pct(result.threshold)}</p>
    <div class="stacked-risk" aria-hidden="true">${riskLevels.map(risk =>
      `<span style="--band:var(--risk-${risk});--count:${summary.risk_counts[risk]}"></span>`).join('')}</div>
    <div class="distribution-list">${riskLevels.map(risk => {
      const content = `${riskLabel(risk)}<small>${risks[risk].range}</small><b>${fmt(summary.risk_counts[risk], '', 0)}</b>`;
      return interactive ? `<button type="button" aria-pressed="false" data-risk="${risk}">${content}</button>` : `<div>${content}</div>`;
    }).join('')}</div>
  </article>`;
}

export function currentPanel(current: CurrentRainfall): string {
  return `<article class="card evaluation"><h2>Current rainfall availability</h2>
    <p>Checked ${time(current.checked_at_utc)} IST.</p>
    <div class="provider-list">${current.providers.map(item => `<div><h3>${html(item.name)}</h3>
      <strong>${html(words(item.status))}</strong><p>${html(item.detail)}</p>
      ${item.native_resolution_deg ? `<p>Native resolution ${item.native_resolution_deg}°</p>` : ''}
      ${item.measurement_end_utc ? `<p>Last measured ${time(item.measurement_end_utc)} IST</p>` : ''}
      ${item.measurement_end_utc ? `<p>Provider publication ${item.published_utc ? `${time(item.published_utc)} IST` : unavailable}</p>` : ''}
      ${item.initialized_utc ? `<p>Model cycle ${time(item.initialized_utc)} IST · received ${time(item.received_utc)} IST</p>` : ''}
      ${item.readings?.length ? `<ul>${item.readings.map(row => `<li>Station ${html(row.station_id)} · ${fmt(row.rain_mm, 'mm')} · measured
        ${time(row.end_utc)} IST · received ${time(row.received_utc)} IST</li>`).join('')}</ul>` : ''}
    </div>`).join('')}</div></article>`;
}

export function riskOptions(selected = ''): string {
  return option('', 'All categories', selected) + riskLevels.map(risk => option(risk, risks[risk].name, selected)).join('');
}


export function riskLabel(value: Risk): string {
  return `<span class="risk-label" style="--band:var(${riskToken(value)})"><i aria-hidden="true"></i>${risks[value].name}</span>`;
}

export const classification = (value: boolean | null | undefined) => value == null ? unavailable : value ? 'Flood' : 'No flood';

export function forecastPage(container: HTMLElement): () => void {
  container.innerHTML = `${heading('One-hour forecast', 'Review the model output and compare prediction cells across Mumbai.')}
    <details id="forecast-input-disclosure" class="map-input-disclosure" open><summary>Prediction inputs</summary>
      <div id="forecast-controls"></div></details><div class="notice forecast-notice" id="forecast-status" role="status"></div>
    <section id="forecast-kpis" class="stats forecast-stats" aria-label="Forecast summary"></section>
    <section class="card evaluation results-panel" id="forecast-results">
      <div class="panel-title"><h2>Grid predictions</h2><span class="muted">500 m study grid</span></div>
      <div class="table-controls">
        <label>Search grid ID <input id="result-search" type="search" placeholder="43N_…" autocomplete="off"></label>
        <label>Ward <select id="result-ward" aria-label="Ward"><option value="">All wards</option></select></label>
        <label>Risk filter <select id="result-risk">${riskOptions()}</select></label>
        <label>Prediction status <select id="result-class"><option value="">Any status</option><option value="flood">Flood</option>
          <option value="dry">No flood</option><option value="unavailable">Unavailable</option></select></label>
        <label>Sort results <select id="result-sort">
          <option value="descending">Highest probability</option><option value="ascending">Lowest probability</option>
          <option value="grid">Grid ID</option><option value="ward">Ward</option>
        </select></label>
      </div>
      <div class="table-scroll forecast-table" tabindex="0" aria-label="Scrollable grid predictions"><table><thead><tr>
        <th scope="col">Grid ID</th><th scope="col">Ward</th><th scope="col">Probability</th><th scope="col">Risk</th>
        <th scope="col">Model class</th><th scope="col">Rainfall · 1 h</th><th scope="col">Elevation</th>
        <th scope="col">Drainage density</th><th scope="col">Availability</th>
      </tr></thead><tbody id="result-rows"></tbody></table></div>
      <div class="pages"><p id="result-count" class="muted" aria-live="polite"></p>
        <button id="result-prev" type="button">Previous</button><button id="result-next" type="button">Next</button></div>
    </section><div id="forecast-summary"></div>`;
  const unsubscribeControls = mountControls(el('forecast-controls'));
  const stopSizing = mountResponsiveControls(el('forecast-input-disclosure'));
  let page = 0;
  const rowsPerPage = 25;
  const search = el<HTMLInputElement>('result-search');
  const risk = el<HTMLSelectElement>('result-risk');
  const ward = el<HTMLSelectElement>('result-ward');
  const modelClass = el<HTMLSelectElement>('result-class');
  const sort = el<HTMLSelectElement>('result-sort');
  const prev = el<HTMLButtonElement>('result-prev');
  const next = el<HTMLButtonElement>('result-next');

  function compare(a: Prediction, b: Prediction) {
    if (sort.value === 'grid') return a.grid_id.localeCompare(b.grid_id);
    if (sort.value === 'ward') return (a.ward ?? '').localeCompare(b.ward ?? '') || a.grid_id.localeCompare(b.grid_id);
    if (a.flood_probability == null || b.flood_probability == null) {
      return Number(a.flood_probability == null) - Number(b.flood_probability == null) || a.grid_id.localeCompare(b.grid_id);
    }
    return (sort.value === 'ascending' ? 1 : -1) * (a.flood_probability - b.flood_probability) || a.grid_id.localeCompare(b.grid_id);
  }

  function table() {
    const text = search.value.trim().toUpperCase();
    const rows = (forecast.result?.predictions ?? []).filter(row => {
      const status = row.predicted_flood == null ? 'unavailable' : row.predicted_flood ? 'flood' : 'dry';
      return row.grid_id.includes(text) && (!risk.value || row.risk_level === risk.value) &&
        (!ward.value || row.ward === ward.value) && (!modelClass.value || status === modelClass.value);
    }).sort(compare);
    const start = page * rowsPerPage, end = Math.min(rows.length, start + rowsPerPage);
    el('result-count').textContent = rows.length ? `${fmt(start + 1)}–${fmt(end)} of ${fmt(rows.length)} matching cells` : 'No matching cells';
    el('result-rows').innerHTML = rows.slice(start, end).map(row => `<tr>
      <th scope="row"><a class="grid-link" href="#map?cell=${encodeURIComponent(row.grid_id)}" title="Inspect grid on the map">${html(row.grid_id)}${icon('external', 12)}</a></th>
      <td>${html(row.ward)}</td><td class="mono">${row.flood_probability == null ? '—' : `<div class="table-prob">
        <span aria-hidden="true" style="--probability:${row.flood_probability * 100}%;--band:var(${riskToken(row.risk_level)})"></span>${pct(row.flood_probability)}</div>`}</td>
      <td>${riskLabel(row.risk_level)}</td><td>${classification(row.predicted_flood)}</td><td class="mono">${fmt(row.rain_60m_mm, 'mm')}</td>
      <td class="mono">${fmt(row.elevation_m, 'm')}</td><td class="mono">${fmt(row.drain_density_km_km2, 'km/km²')}</td>
      <td title="${html(availability[row.prediction_status] ?? words(row.prediction_status))}">${row.flood_probability == null ? 'Unavailable' : 'Available'}</td></tr>`).join('')
      || '<tr><td colspan="9">No predictions match these filters.</td></tr>';
    prev.disabled = page === 0;
    next.disabled = end >= rows.length;
    (el('result-rows').closest('.table-scroll') as HTMLElement).scrollTop = 0;
  }

  [search, risk, sort, ward, modelClass].forEach(input =>
    input.addEventListener(input === search ? 'input' : 'change', () => { page = 0; table(); }));
  prev.onclick = () => { page -= 1; table(); };
  next.onclick = () => { page += 1; table(); };
  let previous: Forecast | undefined;
  let previousCurrent: CurrentRainfall | undefined;
  const unsubscribe = forecast.subscribe(() => {
    const { result, current } = forecast;
    el('forecast-status').innerHTML = forecastStatus();
    el('forecast-results').hidden = !result;
    if (result === previous && current === previousCurrent) return;
    previous = result;
    previousCurrent = current;
    el('forecast-kpis').innerHTML = result ? forecastStats(result) : '';
    const summary = el('forecast-summary');
    summary.innerHTML = current ? currentPanel(current) : result ? `<div class="evaluation-grid">${distributionPanel(result, true)}${rainfallPanel(result)}</div>` : '';
    summary.querySelectorAll<HTMLButtonElement>('[data-risk]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.risk === risk.value));
      button.onclick = () => {
        risk.value = risk.value === button.dataset.risk ? '' : button.dataset.risk!;
        risk.dispatchEvent(new Event('change'));
        el('forecast-results').scrollIntoView({ block: 'start' });
      };
    });
    const wards = [...new Set(result?.predictions.flatMap(row => row.ward == null ? [] : [row.ward]))].sort();
    const previousWard = ward.value;
    ward.innerHTML = option('', 'All wards', previousWard) + wards.map(item => option(item, item, previousWard)).join('');
    page = 0;
    table();
  });
  risk.addEventListener('change', () => {
    el('forecast-summary').querySelectorAll<HTMLButtonElement>('[data-risk]').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.risk === risk.value)));
  });
  return () => { unsubscribe(); unsubscribeControls(); stopSizing(); };
}


