import { $ } from '../shared/dom.js';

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
