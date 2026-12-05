import { mountKioskGestures } from './shared/kiosk-gestures.js';
import { bindOperationMode } from './components/control/operation-mode.js';
import { mountProjection } from './components/display/projection.js';
import { mountLocale } from './shared/locale.js';
import { $, show, text } from './shared/dom.js';
import { createExhibitClient } from './api/exhibit-client.js';
import { watchExhibitEvents } from './api/exhibit-events.js';
import { setupCockpit, actionNotice, panelLocks } from './components/control/cockpit.js';
import { usePanelConnection } from './hooks/use-panel-connection.js';
import { bindDrivePad } from './components/control/drive-pad.js';
import { bindConfirmation } from './components/control/agent-confirm.js';
import { createActionMenu } from './components/control/action-menu.js';
import { bindAgentChat } from './components/display/agent-chat.js';
import { createActivityFeed } from './components/display/activity-feed.js';
import { mountIcons } from './components/shared/icons.js';
import { mountCredits } from './components/shared/credits-dialog.js';
import { message } from './components/shared/message.js';

mountKioskGestures();
const wall=location.pathname==='/wall';
document.documentElement.toggleAttribute('data-wall',wall);
if(wall){
  document.querySelector('main.shell').inert=true; // The wall stays passive even without animation.
  // Native dialogs escape inert ancestors. Block local input also in their top layer.
  for(const event of ['pointerdown','pointerup','click','dblclick','keydown','wheel','cancel','beforeinput']){
    window.addEventListener(event,e=>{
      if(e.key==='F5'||e.key==='F11'||e.ctrlKey||e.metaKey)return;
      e.preventDefault();e.stopImmediatePropagation();
    },{capture:true,passive:false});
  }
}
let stopProjection;
const setLanguage=mountLocale({wall});
mountIcons();
mountCredits();
message.mount();
const client = createExhibitClient();
const { post } = client;
const syncOperation=bindOperationMode(client);
const menu = createActionMenu();
const { label, kind } = menu;
const feed = createActivityFeed(
  $('chat'),
  cueLabel,
);
const { beginTurn, appendNarration } = feed;
let state,
  connected = false,
  submission = null,
  atlas = null,
  source = null;
const cockpit = setupCockpit(postPanelInput,render);
// Direct entry on the touch display also needs a link to offer confirmations.
// The passive wall never starts or retries a robot connection.
const linkRoute = $('baseActions') ? 'connect' : !wall && $('agentForm') ? 'agent/connect' : null;
const connector = linkRoute && usePanelConnection(
    () => post(linkRoute),
    () =>
      state?.operation?.mode !== 'free' && state?.environment === 'production' &&
      connected &&
      !document.hidden &&
      state?.brain === 'ready' &&
      ['off', 'error'].includes(state.target_status) &&
      !submission &&
      !busy(),
  );
document.addEventListener('visibilitychange', () => connector?.sync());
const interruptible = new Set(['stimulus', 'decoded', 'sent', 'measured']);
const inFlight = new Set([...interruptible, 'stopping']);
let padOwner = null, pendingLift = null;
const normalKeyUp = new Set(['pointer_up', 'key_up', 'direction_change']);
let seenRequest = null;
function isArc(cue) { return /^(forward|backward)_(left|right)$/.test(cue); }
function cueLabel(cue) {
  if(isArc(cue)) return cue.split('_').map(k=>label[k]).join('＋');
  return label[cue] ?? state?.catalog?.find(a=>a.key===cue)?.label;
}
function busy() {
  return inFlight.has(state?.current?.phase);
}
function inputLocks() {
  const cur=state.current, remote=busy(), pending=submission;
  const isDrive=k=>kind[k]==='基础动作'||isArc(k);
  return panelLocks({
    localHeld:!!padOwner?.down,
    localReleased:!!padOwner&&!padOwner.down&&padOwner.id===cur?.id,
    remoteDrive:remote&&isDrive(cur.cue),
    normalRelease:cur?.phase==='stopping'&&cur.stop_reason==='release',
    preset:(remote&&!isDrive(cur.cue))||!!(pending&&!isDrive(pending.cue)),
    face:!!(state.face_busy||cockpit?.pending),
  });
}
function myDirection() {
  const c = state?.current,
    p = padOwner;
  return !!(
    p &&
    p.session === state.session &&
    connected &&
    !state.halted &&
    (!busy() || (p.down && p.id===submission?.id) ||
      ((kind[c.cue] === '基础动作' || isArc(c.cue)) &&
        (c.phase !== 'stopping' || (c.stop_reason === 'release' && normalKeyUp.has(c.input_cause))))) &&
    (p.id === submission?.id ||
      p.id === c?.id ||
      (p.previous?.id && p.previous.id === c?.id) ||
      (!busy() && p.admitting))
  );
}
// Temporary interlocks keep the keycap and keyboard focus in place. An offline key is natively disabled.
function setKeyLock(b, unavailable, locked) {
  if (b.disabled !== unavailable) b.disabled = unavailable;
  const temporary = !unavailable && locked;
  if (temporary === b.hasAttribute('aria-disabled')) return;
  if (temporary) {
    b.setAttribute('aria-disabled', 'true');
    if (b !== document.activeElement) b.tabIndex = -1;
  } else {
    b.removeAttribute('aria-disabled');
    b.removeAttribute('tabindex');
  }
}
const agentChat = !wall ? bindAgentChat({
  stream: client.chat,
  voiceRequest:(body, keepalive) => post('agent/voice',body,keepalive),
  history: client.history,
  follow: client.follow,
  historical: feed.historical,
  begin: (id, prompt) => beginTurn(id, null, true, prompt),
  write: feed.writeReply,
  onNarrating: feed.onNarrating,
  openNeuron: (id) => atlas?.openNeuron(id) ?? false,
  observation: () => ({ round: state?.current?.id ?? null, windows: state?.current?.frames?.length ?? 0 }),
  clearVisitorTurns: feed.clearVisitorTurns,
  clearAll: feed.clearAll,
  endSession: (session) => post('agent/reset', {session}, true),
  discard: feed.discardTurn,
}) : null;
// A click immediately after UP must not overtake its release HTTP request.
async function postPanelInput(route, payload) {
  const lift = pendingLift;
  if (lift && (route === 'cue' || route === 'face')) {
    const reply = await lift.request;
    if (!reply.matched || document.hidden || !connected || state.halted || payload.session !== state.session ||
        padOwner?.down || performance.now() - lift.start > 750) {
      throw new Error('当前还不能执行，请查看控制页状态。');
    }
  }
  return post(route, payload);
}
const driveTransport = {
  renew: ({ id, grip }, seq) => post('renew', { id, grip, seq }),
  release: ({ id, grip, cause }) => {
    const request = post('release', { id, grip, cause }, true);
    if (id !== padOwner?.id || !['key_up','pointer_up'].includes(cause)) return request;
    const lift = pendingLift = { request, start: performance.now() };
    return request.finally(() => { if (pendingLift === lift) pendingLift = null; });
  },
  renewMs: 150,
};
const approval = !wall ? bindConfirmation({
  post,
  onError: (e) => message.error(e.message, { key: 'action' }),
}) : null;
// The service keeps the last result for its journal. A fresh visitor only joins
// a live round; a spectator who saw that round can keep reading its outcome.
function adoptSnapshot(s) {
  const oldId = state?.current?.id,
    cur = s.current;
  if (submission && (cur?.id === submission.id || (submission.accepted && s.seq > submission.from)))
    submission = null;
  if (cur && inFlight.has(cur.phase)) seenRequest = cur.id;
  if (!cur || cur.id !== seenRequest) {
    s.current = null;
    seenRequest = null;
  }
  state = s;
  if (!wall) {
    if (s.current) beginTurn(s.current.id, s.current.cue);
    for (const part of s.messages || []) appendNarration(part.request_id, part, true);
  }
  if (oldId !== s.current?.id) atlas?.clear();
  if (busy() && cur.frames?.length) atlas?.setFrame(cur.frames.at(-1));
}
function render() {
  if (!state) return;
  syncOperation(state.operation,connected);
  const free=state.operation?.mode==='free';
  menu.sync(state);
  const cur = state.current,
    ready = state.target_status === 'ready' && state.brain === 'ready',
    pending = busy();
  const active = connected && !state.halted && interruptible.has(cur?.phase);
  if (submission && submission.session !== state.session) submission = null;
  const unavailable = free || !connected || !ready || state.halted,
    faceLocked = state.face_busy || cockpit?.pending,
    locked = !!submission || pending || faceLocked;
  if (padOwner && (unavailable || padOwner.session !== state.session)) {
    padOwner = null;
    drivePad?.end(); // Do not let a held finger renew into a different control session.
  }
  const steering = myDirection(), locks=inputLocks();
  const nextCue = steering && cur && padOwner.down && padOwner.previous?.id === cur.id ? padOwner.cue : null;
  for (const b of document.querySelectorAll('[data-cue]')) {
    const presetLocked = state.mode === 'real' && b.closest('#presetActions') && !state.real_presets_ready;
    const drive=b.closest('#baseActions');
    setKeyLock(b, unavailable || !!presetLocked, drive ? (drivePad?.conflicts(b.dataset.cue) || (locks.drive && !steering)) : locks.preset);
    const selected=nextCue ?? (active ? cur.cue : null);
    b.classList.toggle('chosen', selected === b.dataset.cue ||
      (drive && isArc(selected) && selected.split('_').includes(b.dataset.cue)));
  }
  document.body.dataset.requestId = cur?.id ?? '';
  document.body.dataset.phase = cur?.phase ?? 'idle';
  if ($('atlas'))
    document.body.toggleAttribute('data-atlas-idle', connected && state.brain === 'ready' && !pending);
  cockpit?.sync(state, connected, locks.face||free);
  connector?.sync(ready);
  agentChat?.sync(connected, free);
  approval?.sync(state, !unavailable && !locked);
}
function apply(ev) {
  if (ev.instance !== state.instance) {
    location.reload();
    return;
  }
  if (ev.seq <= state.seq) return;
  state.seq = ev.seq;
  const d = ev.data,
    rid = ev.request_id;
  if (ev.kind === 'face_preview') {
    cockpit?.agentPreview(d);
    return;
  }
  if (ev.kind === 'system' || ev.kind === 'suggestion') Object.assign(state, d);
  else if (ev.kind === 'stimulus') {
    if (rid === submission?.id) submission = null;
    seenRequest = rid;
    state.current = { id: rid, cue: d.cue, phase: 'stimulus', frames: [], decoded: null, feedback: null };
    if (!wall) beginTurn(rid, d.cue, true);
    atlas?.clear();
    message.dismiss('action');
  } else if (ev.kind === 'stop') {
    drivePad?.end();
    state.halted = true;
    if (rid && state.current?.id === rid) state.current.phase = 'stopping';
  } else if (ev.kind === 'release') {
    drivePad?.end(rid);
    if (state.current?.id === rid)
      Object.assign(state.current, { phase: 'stopping', stop_reason: d.reason, input_cause: d.input_cause });
  } else if (ev.kind === 'message') {
    if (!wall) appendNarration(rid, d);
  } else if (rid && state.current?.id === rid) {
    const c = state.current;
    if (ev.kind === 'activity') {
      c.frames.push(d);
      atlas?.setFrame(d);
    }
    if (ev.kind === 'decoded') {
      c.decoded = d.decoded;
      c.phase = 'decoded';
    }
    if (ev.kind === 'dispatched') c.phase = 'sent';
    if (ev.kind === 'feedback') {
      c.feedback = d;
      c.phase = d.phase;
    }
    if (ev.kind === 'terminal') {
      drivePad?.end(rid);
      c.phase = d.phase;
      c.result = d;
      const notice = actionNotice(state.mode, d);
      if ($('baseActions') && notice) {
        const failed = d.phase === 'failed' || d.end === 'link_lost' || d.end === 'heading_guard';
        (failed ? message.error : message.info)(notice, { key: 'action' });
      }
    }
  }
  render();
}
const canPress = (b) =>
  !!b && !b.disabled && !b.hidden && !b.hasAttribute('aria-disabled') && connected && !inputLocks().preset;
async function beginRound(route, payload) {
  const req = { id: payload.id, cue: payload.cue, session: state.session, from: state.seq, accepted: false };
  submission = req;
  render();
  try {
    await postPanelInput(route, { ...payload, session: req.session });
    req.accepted = true;
  } catch (e) {
    if (submission === req) {
      submission = null;
      message.error(e.message, { key: 'action' });
      render();
    }
    throw e;
  }
}
const drivePad = bindDrivePad($('baseActions'), {
  ...driveTransport,
  canPress: (b) =>
    !!b &&
    !b.disabled &&
    !b.hidden &&
    !b.hasAttribute('aria-disabled') &&
    connected &&
    (!inputLocks().drive || myDirection()),
  press: async ({ cue, id, grip }) => {
    const last = padOwner,
      prior = last?.request ? last : last?.waitingOn;
    const previous =
      prior && (busy() || submission || last.admitting) && myDirection()
        ? { id: prior.id, grip: prior.grip }
        : null;
    const owner = (padOwner = {
      id,
      grip,
      cue,
      session: state.session,
      previous,
      waitingOn: prior,
      down: true,
      admitting: true,
    });
    try {
      // Order two very fast DOWN requests, not their movements. Releasing the
      // second key while the first POST is in flight discards the second DOWN.
      if (previous && prior.request && prior.admitting) {
        await prior.request;
        if (padOwner !== owner || !owner.down || document.hidden || state.session !== owner.session) return;
      }
      owner.waitingOn = null;
      owner.request = beginRound('press', { cue, id, grip, ...(previous ? { previous } : {}) });
      await owner.request;
    } catch (error) {
      if (padOwner === owner) padOwner = null;
      throw error;
    } finally {
      owner.admitting = false;
      render();
    }
  },
  onEnd: (h) => {
    if (padOwner?.id !== h.id) return;
    if (normalKeyUp.has(h.cause)) padOwner.down = false;
    else padOwner = null;
    if (submission?.id === h.id && state.current?.id !== h.id && (!padOwner || padOwner.previous))
      submission = null;
    render();
  },
});
document.addEventListener('click', (e) => {
  // Ignore synthesized clicks on direction keys, including the click following a release.
  const b = e.target.closest?.('#presetActions [data-cue]');
  if (!canPress(b)) return;
  beginRound('cue', { id: crypto.randomUUID().replaceAll('-', ''), cue: b.dataset.cue }).catch(() => {});
});
// Polls and SSE retries describe one outage; never queue a message per attempt.
let linkReported = false;
function reportLinkLoss() {
  if (linkReported || leaving || document.hidden) return;
  linkReported = true;
  message.error('展台连接中断，正在重新连接。', { key: 'link' });
}
async function main() {
  const s = await client.snapshot(wall?'wall':!!$('agentForm'));
  if (leaving) return;
  show('cloudNote', !!s.cloud_chat);
  adoptSnapshot(s);
  render();
  let firstUpdate;
  const linkReady = new Promise(resolve => { firstUpdate = resolve; });
  source = watchExhibitEvents(() => client.events(state.seq, !!$('baseActions')), {
    snapshot(s) {
      if (s.instance !== state.instance) { location.reload(); return; } // New server, new HTTP token.
      connected = true;
      linkReported = false;
      message.dismiss('link');
      adoptSnapshot(s);
      render();
      firstUpdate(true);
    },
    event: apply,
    disconnected() {
      connected = false;
      reportLinkLoss();
      drivePad?.end();
      render();
      firstUpdate(false);
    },
  });
  if ($('atlas')) {
    try {
      const { createAtlas } = await import('./components/atlas/atlas.js');
      atlas = await createAtlas($('atlas'));
      if(leaving){atlas.destroy();return;}
      stopProjection=mountProjection({wall,atlas,client,feed,setLanguage});
      const latest = state.current?.frames?.at(-1);
      if (busy() && latest) atlas.setFrame(latest);
    } catch {
      $('atlas').closest('.brain-scene')?.classList.add('atlas-unavailable');
      message.error('脑图未能加载，请刷新页面再试。', { key: 'atlas', duration: 0 });
    }
  }
  if (await linkReady) await agentChat?.initialView();
}
let bootTimer,
  bootFailures = 0,
  leaving = false;
async function openScreen() {
  if (document.hidden || leaving) return;
  try {
    await main();
  } catch {
    if (!leaving) {
      reportLinkLoss();
      text('cameraNote', '暂时没有画面');
      bootTimer = setTimeout(startScreen, [5000, 10000, 20000, 30000][Math.min(bootFailures++, 3)]);
    }
  } finally {
    if (!leaving && !document.documentElement.hasAttribute('data-screen-ready')) {
      document.documentElement.dataset.screenReady = '';
      // If the optional transition hasn't taken ownership, reveal the page ourselves.
      const curtain = $('screenLoading');
      if (!curtain.hasAttribute('data-managed')) curtain.hidden = true;
      window.dispatchEvent(new Event('exhibit:screen-ready'));
    }
  }
}
let booting = false;
async function startScreen() {
  if (booting || source || leaving) return;
  clearTimeout(bootTimer);
  booting = true;
  try {
    await openScreen();
  } finally {
    booting = false;
  }
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !source) startScreen();
});
startScreen();
window.addEventListener('pagehide', () => {
  leaving = true;
  clearTimeout(bootTimer);
  connector?.destroy();
  feed.destroy();
  source?.close();
  stopProjection?.();
  atlas?.destroy();
  cockpit?.destroy();
  message.destroy();
});
window.addEventListener('pageshow', (e) => {
  if (e.persisted) location.reload();
});
