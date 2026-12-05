import { cameraFrame } from '../api/media.js';

// A session owns its frame URLs, expiry timers and at most one in-flight request.
export function useCameraFeed(view, load = cameraFrame) {
  let channel = '', epoch = 0, request, objectUrl;
  let clock, expiry, discard, recovered, signalVisible = false;

  function clearFrame() {
    clearTimeout(expiry);
    clearTimeout(discard);
    clearTimeout(recovered);
    recovered = null;
    signalVisible = false;
    view.clearFrame();
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = null;
  }
  function reset(next) {
    epoch++;
    channel = next;
    clearTimeout(clock);
    request?.abort();
    request = null;
    clearFrame();
  }
  function display(url, real, lifetime) {
    const old = objectUrl;
    objectUrl = url;
    view.showFrame(url);
    if (old) URL.revokeObjectURL(old);
    clearTimeout(expiry);
    clearTimeout(discard);
    if (real && signalVisible && !recovered) {
      recovered = setTimeout(() => {
        recovered = null;
        signalVisible = false;
        view.clearSignal();
      }, 1200);
    }
    expiry = setTimeout(() => {
      if (!real) return clearFrame();
      clearTimeout(recovered);
      recovered = null;
      signalVisible = true;
      view.markStale();
      discard = setTimeout(clearFrame, 5000);
    }, lifetime);
  }
  async function poll(real, session, ticket) {
    if (ticket !== epoch || !channel || request || document.hidden) return;
    const control = new AbortController();
    request = control;
    const started = performance.now();
    const timeout = setTimeout(() => control.abort(), real ? 920 : 1600);
    let url;
    try {
      const response = await load(real, session, control.signal);
      if (!response.ok) throw Error('Camera frame unavailable');
      const ttl = real ? Number(response.headers.get('X-Frame-Ttl-Ms')) : 1900;
      if (!Number.isFinite(ttl) || ttl <= 0) throw Error('Invalid frame lifetime');
      // Server capture time was already paid. Only subtract transit and local decode.
      const work = real ? Number(response.headers.get('X-Frame-Work-Ms')) : 0;
      const prepaid = Number.isFinite(work) ? Math.max(0, Math.min(work, performance.now() - started)) : 0;
      url = URL.createObjectURL(await response.blob());
      const image = new Image();
      image.src = url;
      await image.decode();
      const left = Math.min(ttl, real ? 850 : 1900) - (performance.now() - started - prepaid);
      if (ticket !== epoch || control.signal.aborted || left <= 0) throw Error('Expired camera frame');
      display(url, real, left);
      url = null;
      return true;
    } catch {
      // Misses never extend a frame's lifetime. Only the real camera retains a marked stale frame.
      if (!real && ticket === epoch && objectUrl) clearFrame();
    } finally {
      clearTimeout(timeout);
      if (url) URL.revokeObjectURL(url);
      if (request === control) request = null;
    }
  }
  function sync(mode, session, enabled) {
    const next = enabled && session ? mode + ':' + session : '';
    if (next === channel) return;
    reset(next);
    if (!next) return;
    const ticket = epoch;
    if (mode !== 'real') {
      const tick = () => poll(false, session, ticket);
      tick();
      clock = setInterval(tick, 380);
      return;
    }
    async function tick() {
      if (ticket !== epoch || document.hidden) return;
      const start = performance.now(), fresh = await poll(true, session, ticket);
      if (ticket === epoch && !document.hidden)
        clock = setTimeout(tick, Math.max(12, (fresh || objectUrl ? 100 : 220) - (performance.now() - start)));
    }
    tick();
  }
  return { sync, destroy: () => reset('') };
}
