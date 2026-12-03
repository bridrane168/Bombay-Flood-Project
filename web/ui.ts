import { html } from './data';

const paths = {
  brand: '<path d="M2 12h4l3-7 5 14 3-7h5"/><path d="M2 20h5m10 0h5"/>',
  overview: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  forecast: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  history: '<path d="M3 12a9 9 0 1 1 2.6 6.4M3 12V5m0 7h7m2-5v5l3 2"/>',
  analysis: '<path d="M3 3v18h18M8 16v-3m5 3V7m5 9v-6"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
  cloud: '<path d="M4 15a4 4 0 0 1 2-7 6 6 0 0 1 11.5 2H19a3 3 0 0 1 1 6M9 15l-1 3m5-4-1 3m5-2-1 3"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 3v3m6-3v3m0 12v3m-6-3v3M3 9h3m-3 6h3m12-6h3m-3 6h3"/>',
  focus: '<path d="M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3m-5 13h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3"/><circle cx="12" cy="12" r="3"/>',
  expand: '<path d="M8 3H3v5m13-5h5v5m0 8v5h-5M3 16v5h5"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  search: '<circle cx="10.8" cy="10.8" r="6.3"/><path d="m16 16 4 4"/>',
  pin: '<path d="M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/>',
  map: '<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3V6Zm6-3v15m6-12v15"/>',
  arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>',
  external: '<path d="M13 5h6v6m0-6-9 9m8-1v6H5V6h6"/>',
  play: '<path d="m8 5 12 7-12 7V5Z"/>',
  drop: '<path d="M12 2c2 4 7 8 7 13a7 7 0 0 1-14 0c0-5 5-9 7-13Z"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  alert: '<path d="m12 3 10 17H2L12 3Zm0 6v4m0 3h.01"/>',
};

export type Icon = keyof typeof paths;

export function icon(name: Icon, size = 16): string {
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">${paths[name]}</svg>`;
}

export function iconButton(id: string, name: Icon, label: string, attributes = ''): string {
  return `<button type="button" class="icon-button" id="${id}" aria-label="${html(label)}" title="${html(label)}" ${attributes}>${icon(name)}</button>`;
}

export function statusChip(label: string, tone = ''): string {
  return `<span class="status-chip ${tone}"><i aria-hidden="true"></i>${html(label)}</span>`;
}
