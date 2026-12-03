import { el, html, modelName, modes, resource } from './data';
import { forecast, forecastPage } from './forecast';
import { icon, iconButton, statusChip } from './ui';
import './styles.css';

const routes = {
  map: { label: 'Overview', icon: 'overview', load: () => import('./map').then(module => module.mapPage) },
  forecast: { label: 'Forecast', icon: 'forecast', load: async () => forecastPage },
  history: { label: 'Historical Events', icon: 'history', load: () => import('./research').then(module => module.historyPage) },
  analysis: { label: 'Model Analysis', icon: 'analysis', load: () => import('./research').then(module => module.analysisPage) },
  layers: { label: 'Data Explorer', icon: 'layers', load: () => import('./research').then(module => module.datasetsPage) },
  project: { label: 'Project Information', icon: 'info', load: () => import('./research').then(module => module.projectPage) },
} as const;
type Route = keyof typeof routes;
const aliases: Record<string, Route> = { observations: 'history', predictions: 'forecast', performance: 'analysis' };

const root = document.querySelector<HTMLDivElement>('#app')!;
root.innerHTML = `<a class="skip-link" href="#content">Skip to content</a>
  <aside class="sidebar" id="sidebar"><a class="brand" href="#map" aria-label="Mumbai Flood Lab home">
    <span class="brand-mark">${icon('brand', 22)}</span><span class="brand-text">Mumbai Flood Lab<small>Flood nowcasting</small></span></a>
    <nav aria-label="Main navigation">${Object.entries(routes).map(([id, route]) =>
      `<a href="#${id}" aria-label="${route.label}" title="${route.label}">${icon(route.icon)}<span>${route.label}</span></a>`).join('')}</nav>
    <section class="system-box" aria-label="System status"><h2>System status</h2><div id="sidebar-status"></div></section>
  </aside>
  <div class="application"><header class="topbar">
    ${iconButton('toggle-sidebar', 'panel', 'Collapse navigation', 'aria-controls="sidebar" aria-expanded="true"')}
    <span class="route-title" id="route-title"></span><a class="prototype" href="#project" title="Simulation-trained machine learning research prototype">Research Prototype</a>
    <div class="top-status" id="top-status"></div>
  </header><main id="content" tabindex="-1"></main></div>`;

const narrow = matchMedia('(max-width: 850px)');
const navButton = el<HTMLButtonElement>('toggle-sidebar');
let collapsed = sessionStorage.getItem('sidebar-collapsed') === 'true';
let drawerOpen = false;
let presentationNav = false;
let backend = 'checking';
let system: { total_cells: number; forecast_horizon_minutes: number } | undefined;

function updateNav() {
  root.classList.toggle('nav-collapsed', collapsed && !narrow.matches);
  root.classList.toggle('nav-open', drawerOpen && narrow.matches);
  root.classList.toggle('presentation-nav', presentationNav);
  const presenting = root.classList.contains('presenting');
  const open = narrow.matches ? drawerOpen : presenting ? presentationNav : !collapsed;
  el('sidebar').inert = narrow.matches && !drawerOpen;
  navButton.setAttribute('aria-expanded', String(open));
  navButton.setAttribute('aria-label', open ? 'Collapse navigation' : 'Expand navigation');
  navButton.title = navButton.getAttribute('aria-label')!;
}

navButton.onclick = () => {
  if (narrow.matches) drawerOpen = !drawerOpen;
  else if (root.classList.contains('presenting')) presentationNav = !presentationNav;
  else {
    collapsed = !collapsed;
    sessionStorage.setItem('sidebar-collapsed', String(collapsed));
  }
  updateNav();
};
root.addEventListener('presentationchange', () => { presentationNav = false; updateNav(); });
narrow.addEventListener('change', () => { drawerOpen = false; updateNav(); });
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && drawerOpen) { drawerOpen = false; updateNav(); navButton.focus(); }
});
document.addEventListener('click', event => {
  const target = event.target as HTMLElement;
  if (!drawerOpen) return;
  const route = target.closest('#sidebar a');
  if (route || !target.closest('#sidebar, #toggle-sidebar')) { drawerOpen = false; updateNav(); }
  if (route) el('content').focus({ preventScroll: true });
});
document.querySelector<HTMLAnchorElement>('.skip-link')!.onclick = event => { event.preventDefault(); el('content').focus(); };
updateNav();

function updateStatus() {
  const result = forecast.result;
  const ready = forecast.options?.model_options.filter(item => item.available).length;
  const total = forecast.options?.model_options.length;
  const tone = backend === 'connected' ? 'good' : backend === 'unavailable' ? 'warning' : '';
  el('sidebar-status').innerHTML = `${statusChip(ready == null ? (forecast.optionsError ? 'Fitted models unavailable' : 'Checking fitted models')
    : `${ready} / ${total} fitted models ready`, ready ? 'good' : forecast.optionsError ? 'warning' : '')}
    ${statusChip(system ? `${system.total_cells.toLocaleString('en-IN')} grid cells loaded` : backend === 'unavailable' ? 'Study data unavailable' : 'Checking study data', tone)}`;
  el('top-status').innerHTML = `<span>${icon('cpu')}${html(result ? modelName(result.algorithm, result.feature_configuration) :
    forecast.options ? modelName(forecast.algorithm, forecast.configuration) : 'Model pending')}</span>
    <span>${icon('cloud')}${html(result ? modes[result.mode] : modes[forecast.mode])}</span>
    <span>${icon('clock')}${result?.forecast_horizon_minutes ?? system?.forecast_horizon_minutes ?? '—'} min</span>
    ${statusChip(backend === 'connected' ? 'Backend connected' : backend === 'unavailable' ? 'Backend unavailable' : 'Checking backend', tone)}`;
}

let leave = () => {};
let navigation = 0;
async function navigate() {
  const version = ++navigation;
  leave();
  leave = () => {};
  const [route, query] = location.hash.slice(1).split('?');
  const name: Route = Object.hasOwn(routes, route) ? route as Route : Object.hasOwn(aliases, route) ? aliases[route] : 'map';
  drawerOpen = false;
  updateNav();
  el('route-title').textContent = routes[name].label;
  document.title = `${routes[name].label} · Mumbai Flood Lab`;
  document.querySelectorAll<HTMLAnchorElement>('nav a').forEach(link => {
    if (link.hash === `#${name}`) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  const content = el('content');
  content.dataset.route = name;
  content.innerHTML = '<p class="loading-state" role="status">Opening workspace…</p>';
  try {
    const render = await routes[name].load();
    if (version !== navigation) return;
    leave = render(content, new URLSearchParams(query));
    window.scrollTo(0, 0);
  } catch (error) {
    if (version === navigation) content.innerHTML = `<p class="inline-error" role="alert">${html((error as Error).message)}</p>`;
  }
}

window.addEventListener('hashchange', () => void navigate());
forecast.subscribe(updateStatus);
void resource<NonNullable<typeof system>>('/system').then(value => {
  system = value;
  backend = 'connected';
}).catch(() => { backend = 'unavailable'; }).finally(updateStatus);
void navigate();
void forecast.initialize();
