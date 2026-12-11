import { $ } from '../shared/dom.js';

// Only windows launched by the local supervisor publish a pulse. X11 can
// read their title without a remote debugging port or a new control API.
function watchFrames(hasSource) {
  let enabled = location.hash === '#venue-kiosk';
  try {
    if (enabled) sessionStorage.setItem('venue.kiosk', '1');
    enabled ||= sessionStorage.getItem('venue.kiosk') === '1';
  } catch { /* Storage may be unavailable in a private window. */ }
  if (!enabled) return;
  let timer, frame;
  const title = document.title;
  const tick = () => {
    const main = document.querySelector('main.shell');
    const panel = $('baseActions') || $('atlas');
    if (!document.hidden && hasSource() && $('screenLoading')?.hidden &&
        main?.offsetWidth && panel?.offsetHeight && !document.querySelector('.atlas-unavailable') &&
        getComputedStyle(main).visibility === 'visible' && getComputedStyle(main).opacity !== '0') {
      document.title = title + ' [mx:' + Date.now() + ']';
    }
    timer = setTimeout(() => { frame = requestAnimationFrame(tick); }, 4000);
  };
  frame = requestAnimationFrame(tick);
  window.addEventListener('pagehide', () => {
    clearTimeout(timer);
    cancelAnimationFrame(frame);
  }, {once:true});
}

function uncover() {
  if (document.documentElement.hasAttribute('data-screen-ready')) return;
  document.documentElement.dataset.screenReady = '';
  // The optional transition may not have adopted the initial cover.
  const curtain = $('screenLoading');
  if (!curtain.hasAttribute('data-managed')) curtain.hidden = true;
  window.dispatchEvent(new Event('exhibit:screen-ready'));
}

export function useScreenStartup({ open, hasSource, onFailure, onLeave }) {
  let timer, failures = 0, starting = false, leaving = false;
  watchFrames(hasSource);
  async function start() {
    if (starting || hasSource() || leaving || document.hidden) return;
    clearTimeout(timer);
    starting = true;
    try {
      await open();
    } catch {
      if (!leaving) {
        onFailure();
        timer = setTimeout(start, [5000, 10000, 20000, 30000][Math.min(failures++, 3)]);
      }
    } finally {
      starting = false;
      if (!leaving) uncover();
    }
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) start(); });
  window.addEventListener('pagehide', () => {
    leaving = true;
    clearTimeout(timer);
    onLeave();
  });
  window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
  return { start, get leaving() { return leaving; } };
}
