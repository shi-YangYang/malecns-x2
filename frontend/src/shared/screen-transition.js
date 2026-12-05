// The first paint is already covered by HTML; adopt it without replaying the entrance.
const curtain = document.getElementById('screenLoading'), main = document.querySelector('main.shell');
const motion = matchMedia('(prefers-reduced-motion: reduce)');
const wall = location.pathname === '/wall';
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
let phase = document.documentElement.hasAttribute('data-screen-ready') ? 'ready' : 'loading';
let generation = 0, deadline, fadeTimer;

const maxWait = 9000;

function cover(timeout = maxWait) {
  clearTimeout(deadline);
  clearTimeout(fadeTimer);
  deadline = setTimeout(uncover, timeout); // Applies to both a stalled boot and a cancelled navigation.
  main.inert = true;
  main.setAttribute('aria-busy', 'true');
  curtain.dataset.managed = '';
  curtain.hidden = false;
  delete curtain.dataset.ready;
}
function uncover() {
  clearTimeout(deadline);
  clearTimeout(fadeTimer);
  phase = 'ready';
  curtain.hidden = true;
  delete curtain.dataset.managed;
  main.inert = wall;
  main.removeAttribute('aria-busy');
}
export function screenReady() {
  if (phase !== 'loading') return;
  phase = 'revealing';
  curtain.dataset.ready = '';
  if (motion.matches || document.hidden) uncover();
  else fadeTimer = setTimeout(uncover, 230);
}
const remaining = maxWait - performance.now();
if (phase === 'loading' && remaining > 0 && !curtain.hidden) cover(remaining);
else uncover(); // A late script must never cover content that is already usable.
window.addEventListener('exhibit:screen-ready', screenReady, {once:true});

// The direction pad also has window-level shortcuts outside its DOM subtree.
window.addEventListener('keydown', e => {
  if (phase !== 'ready' && ['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Enter',' '].includes(e.key)) {
    e.preventDefault(); e.stopImmediatePropagation();
  }
}, true);

document.addEventListener('click', async e => {
  const link = e.target.closest?.('a.screen-nav');
  if (!link || wall || e.defaultPrevented || e.button !== 0 || e.metaKey || e.altKey || e.ctrlKey || e.shiftKey ||
      link.origin !== location.origin || !['/control','/display'].includes(link.pathname) || link.pathname === location.pathname) return;
  e.preventDefault();
  if (phase === 'leaving') return;
  phase = 'leaving';
  const visit = ++generation;
  cover();
  const pending = [];
  window.dispatchEvent(new CustomEvent('exhibit:before-navigate', {detail:{waitUntil:p => pending.push(p)}}));
  await Promise.all([delay(motion.matches ? 0 : 160), Promise.race([Promise.allSettled(pending), delay(350)])]);
  if (visit === generation && phase === 'leaving') location.assign(link.href);
});
window.addEventListener('pagehide', () => { ++generation; clearTimeout(deadline); clearTimeout(fadeTimer); });
window.addEventListener('pageshow', e => {
  if (e.persisted) {
    // app.js reloads the closed event feed on history restore. Don't reveal the cached screen first.
    phase = 'leaving';
    cover();
  }
});
