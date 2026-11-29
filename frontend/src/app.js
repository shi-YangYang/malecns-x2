import { $, show, text } from './shared/dom.js';
import { createExhibitClient } from './api/exhibit-client.js';
import { setupCockpit, panelConnection } from './components/control/cockpit.js';
import { bindDrivePad } from './components/control/drive-pad.js';
import { bindConfirmation } from './components/control/agent-confirm.js';
import { createActionMenu } from './components/control/action-menu.js';
import { bindAgentChat } from './components/display/agent-chat.js';
import { createActivityFeed } from './components/display/activity-feed.js';
import { mountIcons } from './components/shared/icons.js';
import { mountCredits } from './components/shared/credits-dialog.js';
import { message } from './components/shared/message.js';

mountIcons();
mountCredits();
message.mount();
const client = createExhibitClient();
const { post } = client;
const menu = createActionMenu();
const { label, kind } = menu;
const feed = createActivityFeed(
  $('chat'),
  (cue) => label[cue] ?? state?.catalog?.find((a) => a.key === cue)?.label,
);
const { beginTurn, appendNarration } = feed;
const phaseText = {
  stimulus: '正在接收',
  decoded: '收到信号',
  sent: '准备动作',
  measured: '动起来了',
  stopping: '正在停止',
  neutral: '方向已回中',
  completed: '动作完成',
  stopped: '已停稳',
  cancelled: '已取消',
  yielded: '手柄已接管',
  held: '这次没动',
  failed: '未确认完成',
};
let state,
  connected = false,
  submission = null,
  atlas = null,
  source = null;
const cockpit = setupCockpit(post);
const connector =
  $('baseActions') &&
  panelConnection(
    () => post('connect'),
    () =>
      state?.environment === 'production' &&
      connected &&
      !document.hidden &&
      state?.brain === 'ready' &&
      ['off', 'error'].includes(state.target_status) &&
      !submission &&
      !busy(),
  );
document.addEventListener('visibilitychange', () => connector?.sync());
const interruptible = new Set(['stimulus', 'decoded', 'sent', 'measured']);
const inFlight = new Set([...interruptible, 'stopping']),
  sendingControls = new Set();
let stoppingId = null,
  padOwner = null;
const normalKeyUp = new Set(['pointer_up', 'key_up', 'direction_change']);
let seenRequest = null;
function busy() {
  return inFlight.has(state?.current?.phase);
}
function myDirection() {
  const c = state?.current,
    p = padOwner;
  return !!(
    p &&
    p.session === state.session &&
    connected &&
    !state.halted &&
    (!busy() ||
      (kind[c.cue] === '基础动作' &&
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
const agentChat = bindAgentChat({
  post,
  begin: (id, prompt) => beginTurn(id, null, true, prompt),
  answer: (id, t) => appendNarration(id, { time: 0, text: t }),
  openNeuron: (id) => atlas?.openNeuron(id) ?? false,
  observation: () => ({ round: state?.current?.id ?? null, windows: state?.current?.frames?.length ?? 0 }),
  clearChat: feed.clearVisitorTurns,
  discard: feed.discardTurn,
});
const driveTransport = {
  renew: ({ id, grip }, seq) => post('renew', { id, grip, seq }),
  release: ({ id, grip, cause }) => post('release', { id, grip, cause }, true),
  renewMs: 150,
};
const approval = bindConfirmation({
  post,
  ...driveTransport,
  gesture: (item) =>
    beginRound('cue', { id: crypto.randomUUID().replaceAll('-', ''), cue: item.cue, suggestion: item.id }),
  direction: (item, { id, grip }) => beginRound('press', { id, grip, cue: item.cue, suggestion: item.id }),
});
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
  if (s.current) beginTurn(s.current.id, s.current.cue);
  for (const part of s.messages || []) appendNarration(part.request_id, part, true);
  if (oldId !== s.current?.id) atlas?.clear();
  if (busy() && cur.frames?.length) atlas?.setFrame(cur.frames.at(-1));
}
function waitingHint(s) {
  if (s.brain === 'warming') return '正在准备…';
  if (s.target_status === 'error')
    return s.environment === 'production'
      ? '连接暂时中断，正在自动重试…'
      : s.mode === 'dev'
        ? '仿真未连接'
        : '机器人未连接';
  if (['off', 'starting'].includes(s.target_status))
    return s.mode === 'real' ? '正在连接机器人…' : '正在连接仿真…';
  if (s.mode !== 'real' || s.target_status !== 'waiting') return '';
  if (s.wireless_connected === false) return '等待无线连接…';
  const why = s.target_error || '等待机器人就绪';
  if (why.includes('运控报告 SAFE')) return '机器人处于保护状态，方向键暂未开放';
  return why;
}
function render() {
  if (!state) return;
  const focused = document.activeElement;
  menu.sync(state);
  const cur = state.current,
    ready = state.target_status === 'ready' && state.brain === 'ready',
    pending = busy();
  const active = connected && !state.halted && interruptible.has(cur?.phase);
  if (!pending || state.halted || stoppingId !== cur?.id) stoppingId = null;
  const unavailable = !connected || !ready || state.halted,
    locked = !!submission || pending;
  if (unavailable || (padOwner && padOwner.session !== state.session)) padOwner = null;
  const steering = myDirection();
  const cue = active ? cur.cue : !unavailable ? submission?.cue : null;
  const expired = cur?.result?.end === 'expired';
  const drift =
    cur?.stop_reason === 'heading_guard' ||
    cur?.feedback?.drive_end === 'heading_guard' ||
    cur?.result?.end === 'heading_guard';
  const nextCue = steering && cur && padOwner.down && padOwner.previous?.id === cur.id ? padOwner.cue : null;
  const hint = nextCue
    ? '切换到：' + label[nextCue]
    : cur?.phase === 'stopping'
      ? drift
        ? '方向偏了，正在收步…'
        : state.environment === 'production' && kind[cur.cue] !== '基础动作'
          ? '正在等待肢体动作结束…'
          : steering
            ? '松开已回中，可按其他方向'
            : '正在停止…'
      : state.halted
        ? '互动已暂停'
        : cue
          ? '本轮动作：' + label[cue]
          : !unavailable && expired
            ? '按住信号中断，松开后再按'
            : !unavailable && drift && cur?.phase === 'stopped'
              ? '已站稳，松开再按就能继续'
              : !unavailable
                ? '点按控制'
                : waitingHint(state);
  text(
    'readiness',
    !connected
      ? '正在连接展台…'
      : state.wireless_connected
        ? ['无线已连接', hint].filter(Boolean).join(' · ')
        : hint,
  );
  for (const b of document.querySelectorAll('[data-cue]')) {
    const presetLocked = state.mode === 'real' && b.closest('#presetActions') && !state.real_presets_ready;
    setKeyLock(b, unavailable || !!presetLocked, locked && !(steering && b.closest('#baseActions')));
    b.classList.toggle('chosen', nextCue ? nextCue === b.dataset.cue : active && cur.cue === b.dataset.cue);
  }
  if ($('stop')) $('stop').disabled = !(active || (steering && padOwner.down)) || stoppingId === cur?.id;
  if ($('resume')) setKeyLock($('resume'), !connected, sendingControls.has('resume'));
  show('resume', state.halted && !pending && ready);
  // These controls can disappear under a visitor's finger or keyboard focus.
  // Return to the status, not to a key that Enter could inadvertently execute.
  if (
    ['resume', 'stop'].includes(focused?.id) &&
    (focused.hidden || focused.disabled) &&
    (document.activeElement === focused || document.activeElement === document.body)
  )
    $('readiness').parentElement.focus({ preventScroll: true });
  text('decoded', cur?.decoded ? label[cur.decoded] || '—' : cur?.phase === 'held' ? '没听清' : '—');
  text(
    'feedback',
    !connected
      ? '正在连接'
      : state.brain === 'error' || state.target_status === 'error'
        ? '暂时离线'
        : !cur
          ? state.halted
            ? '互动已暂停'
            : '等待互动'
          : cur.cue === 'idle' && cur.phase === 'sent'
            ? '正在站稳'
            : phaseText[cur.phase] || '等待回应',
  );
  document.body.dataset.requestId = cur?.id ?? '';
  document.body.dataset.phase = cur?.phase ?? 'idle';
  if ($('atlas'))
    document.body.toggleAttribute('data-atlas-idle', connected && state.brain === 'ready' && !pending);
  cockpit?.sync(state, connected);
  connector?.sync(ready);
  agentChat?.sync(connected);
  approval?.sync(state, connected && !unavailable && !locked, connected && !unavailable);
}
function directionNotice(d) {
  const reason = d?.message;
  if (d?.end === 'link_lost') return '无线连接中断，没收到机器人最后的回执。正在自动重连。';
  if (d?.receipt_recovered && d?.stopped) return '机器人已回报停稳。无线连接正在恢复。';
  if (d?.phase === 'yielded') return '手柄已接管。等机器人站稳，再重新按方向键。';
  if (
    d?.phase !== 'failed' &&
    ['pointer_cancel', 'lost_capture', 'contact_lost', 'left_key', 'focus_lost', 'page_hidden'].includes(
      d?.input_cause,
    )
  )
    return '触摸或焦点已离开，本次按住已结束。松开后重新按住。';
  if (state.mode === 'real' && typeof reason === 'string') {
    if (reason.includes('起步') || reason.includes('持续行走')) return '机器人没能持续行走，本轮已结束。';
    if (reason.includes('首条指令未收到')) return '机器人没有确认本次控制权，本轮已结束。';
    if (reason.includes('偏航')) return '机器人偏离了开始时的朝向，已停止发送方向指令。';
    if (reason.startsWith('已停稳，未确认')) return reason;
  }
  return d?.phase === 'failed' ? '这次没能确认动作完成，请稍后再试。' : '';
}
function apply(ev) {
  if (ev.kind === 'snapshot') {
    if (ev.data.instance !== state.instance) {
      location.reload();
      return;
    }
    adoptSnapshot(ev.data);
    render();
    return;
  }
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
    beginTurn(rid, d.cue, true);
    atlas?.clear();
    message.dismiss('action');
  } else if (ev.kind === 'stop') {
    approval?.end();
    drivePad?.end();
    state.halted = true;
    if (rid && state.current?.id === rid) state.current.phase = 'stopping';
  } else if (ev.kind === 'release') {
    drivePad?.end(rid);
    approval?.end(rid);
    if (state.current?.id === rid)
      Object.assign(state.current, { phase: 'stopping', stop_reason: d.reason, input_cause: d.input_cause });
  } else if (ev.kind === 'message') {
    appendNarration(rid, d);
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
      approval?.end(rid);
      c.phase = d.phase;
      c.result = d;
      const notice = directionNotice(d);
      if ($('baseActions') && notice) {
        const failed = d.phase === 'failed' || d.end === 'link_lost' || d.end === 'heading_guard';
        (failed ? message.error : message.info)(notice, { key: 'action' });
      }
    }
  }
  render();
}
const canPress = (b) =>
  !!b && !b.disabled && !b.hidden && !b.hasAttribute('aria-disabled') && !submission && !busy() && connected;
async function beginRound(route, payload) {
  const req = { id: payload.id, cue: payload.cue, from: state.seq, accepted: false };
  submission = req;
  render();
  try {
    await post(route, { ...payload, session: state.session });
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
    ((!submission && !busy()) || myDirection()),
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
for (const id of ['stop', 'resume'])
  if ($(id))
    $(id).addEventListener('click', async () => {
      if ($(id).disabled || $(id).hidden || $(id).hasAttribute('aria-disabled')) return;
      const rid = state.current?.id;
      if (id === 'stop') stoppingId = rid;
      else sendingControls.add(id);
      render();
      try {
        await post(id);
      } catch (e) {
        if (id === 'stop' && stoppingId === rid) stoppingId = null;
        message.error(e.message, { key: 'action' });
      } finally {
        sendingControls.delete(id);
        render();
      }
    });
// Polls and SSE retries describe one outage; never queue a message per attempt.
let linkReported = false;
function reportLinkLoss() {
  if (linkReported || leaving || document.hidden) return;
  linkReported = true;
  message.error('展台连接中断，正在重新连接。', { key: 'link' });
}
async function main() {
  const s = await client.snapshot(!!$('agentForm'));
  if (leaving) return;
  show('cloudNote', !!s.cloud_chat);
  adoptSnapshot(s);
  render();
  source = client.events(state.seq, !!$('baseActions'));
  source.onopen = () => {
    connected = true;
    linkReported = false;
    message.dismiss('link');
    render();
  };
  source.onerror = () => {
    connected = false;
    reportLinkLoss();
    drivePad?.end();
    render();
  };
  source.onmessage = (e) => apply(JSON.parse(e.data));
  if ($('atlas')) {
    try {
      const { createAtlas } = await import('./components/atlas/atlas.js');
      atlas = await createAtlas($('atlas'));
      const latest = state.current?.frames?.at(-1);
      if (busy() && latest) atlas.setFrame(latest);
    } catch {
      $('atlas').closest('.brain-scene')?.classList.add('atlas-unavailable');
      message.error('脑图未能加载，请刷新页面再试。', { key: 'atlas', duration: 0 });
    }
  }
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
      text('readiness', '正在重新连接展台…');
      text('cameraNote', '暂时没有画面');
      bootTimer = setTimeout(startScreen, [5000, 10000, 20000, 30000][Math.min(bootFailures++, 3)]);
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
  atlas?.destroy();
  cockpit?.destroy();
  message.destroy();
});
window.addEventListener('pageshow', (e) => {
  if (e.persisted) location.reload();
});
