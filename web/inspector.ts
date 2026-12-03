
import {
  availability, configurations, fields, fmt, html, hour, modelName, pct, sourceLink, time, unavailable, words,
} from './data';
import type { Cell, Forecast, Grid, History, Prediction } from './data';
import { classification, riskLabel } from './forecast';
import { icon, iconButton } from './ui';

const list = (items: string[] | null | undefined) => items?.length ? items.join(', ') : unavailable;
const rows = (items: [string, unknown][]) => `<dl>${items.map(([label, value]) =>
  `<div><dt>${html(label)}</dt><dd>${html(value)}</dd></div>`).join('')}</dl>`;

function detail(id: string, title: string, items: [string, unknown][], intro = '', extra = ''): string {
  return `<details data-detail="${id}" class="detail-section"><summary>${title}</summary>
    ${intro ? `<p class="muted">${html(intro)}</p>` : ''}${rows(items)}${extra}</details>`;
}

export function inspectorIdle(result?: Forecast, grid?: Grid): string {
  const top = (result?.predictions ?? []).filter(row => row.flood_probability != null)
    .sort((a, b) => b.flood_probability! - a.flood_probability! || a.grid_id.localeCompare(b.grid_id)).slice(0, 5);
  const summary = result?.summary;
  const total = summary?.total_cells ?? grid?.features.length;
  const eligible = summary?.eligible_cells ?? grid?.features.filter(cell => cell.properties.eligibility === 'eligible').length;
  const coverage = total && summary ? summary.available_cells / total * 100 : 0;
  return `<div class="inspector-idle">
    <div class="empty-cell"><span class="inspector-symbol">${icon('focus', 19)}</span><div><strong>Inspect a grid cell</strong>
      <p>Select a cell on the map or enter its grid ID.</p></div></div>
    <div class="coverage-box"><div><h3>Prediction coverage</h3><strong class="mono">${summary ? pct(coverage / 100) : '—'}</strong></div>
      <div class="coverage-track" aria-hidden="true"><span style="width:${coverage}%"></span></div>
      <small>${summary ? `${fmt(summary.available_cells, '', 0)} of ${fmt(total, '', 0)} cells with predictions`
        : eligible != null ? `${fmt(eligible, '', 0)} prediction-eligible cells` : 'Loading study grid…'}</small>
    </div>
    <div class="inspector-rank"><h3>Highest model probabilities</h3>
      ${top.length ? top.map(row => `<button type="button" data-grid="${html(row.grid_id)}">
        <span><b class="mono">${html(row.grid_id)}</b><small>${row.ward ? `Ward ${html(row.ward)}` : 'Ward unavailable'}</small></span>
        <strong class="mono" style="--band:var(--risk-${row.risk_level})">${pct(row.flood_probability)}</strong>${icon('arrow', 14)}</button>`).join('')
        : '<p class="muted">Run a prediction to rank grid cells.</p>'}</div>
  </div>`;
}

export function cellDetails(cell: Cell, row?: Prediction, result?: Forecast, context?: History, target?: string): string {
  const p = cell.properties;
  const evidence = row?.historical_flood_information ?? context;
  const probability = row?.flood_probability;
  const status = row?.prediction_status ?? p.eligibility;
  const explanation = status === 'eligible' ? 'Run a supported rainfall scenario to score this cell.' :
    availability[status] ?? words(status);
  const band = row?.risk_level ?? 'unavailable';
  const historySources = evidence?.incidents?.length ? `<ul class="incident-sources">${evidence.incidents.map(incident =>
    `<li>${sourceLink(incident.source, `${incident.date} · ${incident.name}`)}</li>`).join('')}</ul>` : '';
  return `<div class="cell-heading"><div><strong class="mono">${html(p.cell_id)}</strong>
    <p>${p.ward ? `Ward ${html(p.ward)} · ` : ''}<span class="mono">${fmt(p.latitude, '°', 4)}, ${fmt(p.longitude, '°', 4)}</span></p></div>
    ${iconButton('clear-cell', 'close', 'Clear selected grid')}</div>
    <section class="cell-identity" style="--band:var(--risk-${band})">
      <div class="cell-probability"><span>Flood probability</span><strong class="mono">${probability == null ? '—' : pct(probability)}</strong></div>
      ${riskLabel(band)}
      <div class="coverage-track" aria-hidden="true"><span style="width:${(probability ?? 0) * 100}%"></span></div>
      ${probability == null ? `<p class="cell-explanation">${html(explanation)}</p>` : rows([
        ['Model classification', classification(row?.predicted_flood)],
        ['Forecast generated for', `${time(row?.issue_timestamp)} IST`],
        ['Prediction valid at', `${time(row?.target_timestamp)} IST`],
        ['Fitted model', row ? modelName(row.algorithm, row.feature_configuration) : unavailable],
      ])}
    </section>
    ${Object.entries(fields).map(([group, values], index) => detail(`features-${index}`, group, [
      ...values.map(([key, label, unit]): [string, string] => {
        const value = row?.[key] ?? p[key];
        return [label, unit === '%' ? pct(value) : fmt(value, unit)];
      }),
      ...(group === 'Rainfall' ? [
        ['Rainfall source', result?.rainfall.name],
        ...((result?.rainfall.hourly ?? []).map((item, i): [string, string] =>
          [`Hour ending ${hour(item.end_utc)} IST`, fmt(row?.rainfall_history_mm[i], 'mm')])),
      ] as [string, unknown][] : []),
    ], group === 'Rainfall' ? 'Completed hourly rainfall inputs.' : 'Grid geography. Used as model inputs where included in the fitted configuration.')).join('')}
    ${detail('history', 'Historical evidence', [
      ['Recorded incidents', fmt(evidence?.incident_count)], ['Recorded dates', list(evidence?.incident_dates)],
      ['Registered locations', list(evidence?.registered_locations)], ['Reports source', evidence?.register_source],
      ['Nearest report', fmt(evidence?.distance_to_recorded_waterlogging_m, 'm')], ['Report coverage', evidence?.report_coverage],
      ['OPERA valid overpasses', fmt(evidence?.opera_valid_observations)], ['OPERA detections', fmt(evidence?.opera_detection_count)],
      ['OPERA detection frequency', pct(evidence?.opera_detection_frequency)], ['OPERA mean coverage', pct(evidence?.opera_mean_coverage)],
      ['OPERA source', evidence?.opera_source], ['GFM valid scenes', fmt(evidence?.gfm_valid_observations)],
      ['GFM detections', fmt(evidence?.gfm_detection_count)], ['GFM detection frequency', pct(evidence?.gfm_detection_frequency)],
      ['GFM mean coverage', pct(evidence?.gfm_mean_coverage)], ['GFM source', evidence?.gfm_source],
    ], 'Incident reports and satellite observations provide historical context.', historySources)}
    ${detail('model', 'Model information', [
      ['Fitted artifact', row?.model_id], ['Model inputs', row ? configurations[row.feature_configuration] : unavailable],
      ['Classification threshold', pct(row?.classification_threshold)], ['Calibration', result?.calibration.method],
      ['Forecast horizon', fmt(row?.forecast_horizon_minutes, 'min')],
      ['Label provenance', row?.training_label_provenance ? 'Offline hydrological simulation' : unavailable],
      ['Target definition', row?.prediction_target ?? target],
    ])}
    ${detail('geometry', 'Study grid', [['Nominal grid size', '500 m × 500 m'],
      ['Clipped area', fmt(p.area_m2, 'm²', 0)], ['Eligibility', availability[p.eligibility] ?? words(p.eligibility)]])}`;
}

