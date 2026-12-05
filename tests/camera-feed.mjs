import assert from 'node:assert/strict';
import test from 'node:test';
import { useCameraFeed } from '../frontend/src/hooks/use-camera-feed.js';

const settle = () => new Promise(resolve => setImmediate(resolve));
const frame = { ok: true, headers: new Headers({'X-Frame-Ttl-Ms':'500'}), blob: async () => new Blob(['frame']) };

test('a missed real frame goes stale then clears; a late frame cannot cross sessions', async t => {
  const oldDocument = globalThis.document, oldImage = globalThis.Image;
  globalThis.document = {hidden:false};
  globalThis.Image = class { async decode() {} };
  t.after(() => {
    if (oldDocument === undefined) delete globalThis.document; else globalThis.document = oldDocument;
    if (oldImage === undefined) delete globalThis.Image; else globalThis.Image = oldImage;
  });
  t.mock.timers.enable({apis:['setTimeout','setInterval']});
  t.mock.method(performance, 'now', () => 0);
  const painted = [], requests = [];
  const feed = useCameraFeed({
    showFrame: () => painted.push('frame'), clearFrame: () => painted.push('clear'),
    markStale: () => painted.push('stale'), clearSignal: () => painted.push('recovered'),
  }, (real, session, signal) => new Promise(resolve => requests.push({real, session, signal, resolve})));
  t.after(feed.destroy);
  feed.sync('real', 'one', true);
  feed.sync('real', 'one', true);
  assert.equal(requests.length, 1);
  requests[0].resolve(frame);
  await settle();
  t.mock.timers.tick(100);
  requests[1].resolve({ok:false});
  await settle();
  assert.deepEqual(painted, ['clear','frame']);
  t.mock.timers.tick(400);
  assert.equal(painted.at(-1), 'stale');
  t.mock.timers.tick(5000);
  assert.equal(painted.at(-1), 'clear');
  const late = requests.at(-1);
  feed.sync('real', 'two', true);
  assert.equal(late.signal.aborted, true);
  assert.equal(requests.at(-1).session, 'two');
  late.resolve(frame);
  await settle();
  assert.equal(painted.filter(s => s === 'frame').length, 1);
  requests.at(-1).resolve(frame);
  await settle();
  assert.equal(painted.at(-1), 'frame');
  feed.destroy();
  const count = requests.length;
  t.mock.timers.tick(6000);
  assert.equal(requests.length, count);
});
