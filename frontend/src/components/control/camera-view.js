import { $, text } from '../../shared/dom.js';
import { useCameraFeed } from '../../hooks/use-camera-feed.js';

export function mountCameraView() {
  const image = $('camera'), standby = $('cameraOff'), signal = $('cameraSignal');
  const reticle = standby.querySelector('.camera-reticle');
  const feed = useCameraFeed({
    showFrame(url) {
      image.src = url;
      image.hidden = false;
      standby.hidden = true;
      delete image.dataset.stale;
    },
    clearFrame() {
      signal.hidden = true;
      delete image.dataset.stale;
      image.hidden = true;
      standby.hidden = false;
      image.removeAttribute('src');
    },
    markStale() {
      image.dataset.stale = '';
      signal.hidden = false;
    },
    clearSignal() { signal.hidden = true; },
  });

  function sync({ mode, session, target_status: status }, online) {
    const real = mode === 'real';
    document.body.dataset.cameraKind = real ? 'real' : 'sim';
    reticle.hidden = !real;
    image.alt = real ? '灵犀 X2 前置相机实时视野' : '灵犀 X2 的实时仿真画面';
    const looking = real ? ['starting', 'waiting', 'ready'].includes(status) : status === 'ready';
    feed.sync(mode, session, (online || real) && looking && !document.hidden);
    text('cameraNote', real ? '等待相机画面' : status === 'error' ? '仿真暂无画面' : '等待仿真画面');
  }
  return { sync, destroy: feed.destroy };
}
