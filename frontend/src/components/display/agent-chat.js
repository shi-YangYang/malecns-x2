import { bindTouchKeyboard } from './touch-keyboard.js';
import { bindChatVoice } from './chat-voice.js';
import { getLocale } from '../../shared/locale.js';
// Only the display owns a composer. View navigation and action suggestions are distinct.
import { AgentBusyError, AgentContextResetError } from '../../api/agent-stream.js';
import { historyWindow, tabContext } from './chat-history.js';
import { message } from '../shared/message.js';
const $ = id => document.getElementById(id);
const newSession = () => crypto.randomUUID().replaceAll('-', '');
const regions = {left:'左视叶', right:'右视叶', central:'中央脑', vnc:'腹神经索'};

function bindComposer(form, {state, ask, voiceRequest, voiceTurns}) {
  const input = $('agentPrompt'), send = $('agentSend'), reset = $('agentReset');
  const welcome = $('chatWelcome'), starters = [...welcome.querySelectorAll('.starter-prompt')];
  let composing = false, edits = 0;
  const mic = bindChatVoice($('agentVoice'),voiceRequest,sync,voiceTurns);
  const keyboard = bindTouchKeyboard(input,$('agentKeyboard'),sync);
  function sync() {
    const {online, busy} = state();
    mic?.sync(online, busy);
    const blocked = busy || !!mic?.locked();
    if (!online || blocked) composing = false;
    input.disabled = !online || blocked;
    keyboard?.sync(input.disabled);
    send.disabled = input.disabled || keyboard?.composing() || composing || !input.value.trim();
    reset.disabled = blocked; // An idle visitor can clear the conversation even offline.
    for (const button of starters) button.disabled = input.disabled;
    form.setAttribute('aria-busy', String(blocked));
  }
  function fit() {
    input.style.removeProperty('height');
    if (input.value) input.style.height = input.scrollHeight + 'px';
  }
  function setDraft(text) {
    input.value = text;
    fit(); sync();
  }
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (!input.disabled && !send.disabled && !composing) void ask();
  });
  for (const button of starters) {
    button.addEventListener('click', e => {
      if (button.disabled || welcome.hidden) return;
      if (!e.detail) input.focus({preventScroll:true});
      // A preset submits its own text; it never takes over the visitor's draft or IME.
      void ask(button.textContent.trim());
    });
  }
  input.addEventListener('input', () => { edits++; fit(); sync(); });
  window.addEventListener('resize', fit);
  input.parentElement.addEventListener('click', e => {
    if (e.target === e.currentTarget && !input.disabled) input.focus();
  });
  input.addEventListener('compositionstart', () => { edits++; composing = true; sync(); });
  input.addEventListener('compositionend', () => { composing = false; sync(); });
  input.addEventListener('keydown', e => {
    if (e.key !== 'Enter' || e.shiftKey || e.isComposing || composing || e.keyCode === 229) return;
    e.preventDefault();
    if (!e.repeat && !send.disabled) form.requestSubmit(send);
  });
  return {sync, setDraft, checkPlayback: queued => mic?.checkPlayback(queued), stopVoice() { mic?.stop(); }, clear() { composing = false; setDraft(''); },
    draft: () => input.value, revision: () => edits};
}

export function bindAgentChat({stream, voiceRequest, history, follow, historical, begin, write, observation, openNeuron,
  clearVisitorTurns, clearAll, endSession, discard, onNarrating}) {
  const form = $('agentForm');
  if (!form) return null;
  const book = history ? tabContext() : null, prior = book?.read() ?? {};
  let session = prior.id || newSession(), sessionUsed = !!prior.used;
  let topic = prior.topic ?? null, view = prior.view ?? null, focus = prior.focus ?? null;
  let forgottenRound = prior.omit ?? null, viewRevision = prior.nav ?? 0;
  let pending = prior.pending ?? null, origin = prior.origin ?? viewRevision, retryDraft = null;
  let voiceCandidate = prior.voiceCandidate ?? null;
  let online = false, current = null, narrating = false;
  let recovering = null, needsRead = sessionUsed || !!voiceCandidate, retryTimer = 0, failures = 0, leaving = false, flushing = false;
  const retired = new Set(prior.retired ?? []);
  const stage = $('chat').parentElement;
  stage.toggleAttribute('data-recovering', needsRead);
  function save() {
    book?.save({id:session, used:sessionUsed, topic, view, focus, nav:viewRevision, omit:forgottenRound,
      pending, origin, voiceCandidate, retired:[...retired]});
  }
  const busy = () => !!(current || narrating || recovering || (needsRead && (online || pending)));
  const composer = bindComposer(form, {
    state: () => ({online, busy: busy()}), ask, voiceRequest,
    voiceTurns:{
      context() {
        if (!history) return null;
        voiceCandidate=newSession(); origin=viewRevision; save();
        return {session,turn:voiceCandidate,...visibleContext()};
      },
      admitted(turn) {
        if (turn!==voiceCandidate || leaving) return;
        voiceCandidate=null; pending=turn; sessionUsed=true; needsRead=true; save();
        void recover(); // Attach to the server's single producer; never POST a second question.
      },
      ended(turn) {
        if (voiceCandidate===turn && !leaving && !document.hidden) {voiceCandidate=null; save();}
      },
    },
  });
  const pages = history && historyWindow({
    available: () => online && !needsRead && !recovering,
    box:$('chat'), load:(cursor, signal) => history({session, ...cursor}, signal),
    discard, insert:(row, before) => {
      const reply = historical(row, before);
      links(reply, row.reply, () => false);
      return reply.group;
    },
    onError:e => {
      if (e instanceof AgentContextResetError) reset({unavailable:true});
      else message.info('较早的消息暂未载入，稍后再滚动试试。', {key:'chat-history'});
    },
  });
  onNarrating?.(active => { narrating = active; composer.sync(); });

  async function purgeRetired() {
    if (!online || flushing || !retired.size) return;
    flushing = true;
    try {
      for (const old of retired) {
        if (!online) break;
        await endSession(old);
        retired.delete(old);
        if (!leaving) save();
      }
    } catch { /* Only cleanup of an old context, never a question, is retried. */ }
    finally { flushing = false; }
  }
  function stopRead() {
    clearTimeout(retryTimer); retryTimer = 0;
    recovering?.abort(); recovering = null; stage.removeAttribute('data-recovering');
    pages?.stop();
  }
  function retryRead() {
    needsRead = true; composer.sync();
    if (!online || leaving || retryTimer) return;
    stage.toggleAttribute('data-recovering', true);
    retryTimer = setTimeout(() => { retryTimer=0; void recover(); }, [600,1600,3500,6000][Math.min(failures++,3)]);
  }
  function reset({unavailable = false} = {}) {
    if (current) return;
    composer.stopVoice();
    stopRead(); needsRead = false; failures = 0; retryDraft = pending = voiceCandidate = null;
    forgottenRound = observation().round;
    topic = view = focus = null; viewRevision++;
    if (sessionUsed && !unavailable) {
      retired.add(session);
      if (retired.size > 16) retired.delete(retired.values().next().value);
    }
    session = newSession(); sessionUsed = false; save(); void purgeRetired();
    pages?.clear();
    if (!unavailable) composer.clear();
    message.dismiss('chat'); message.dismiss('chat-history');
    if (unavailable) {
      clearVisitorTurns();
      message.info('之前的对话已不可用，已开始新对话。', {key:'chat'});
    } else clearAll(forgottenRound);
    composer.sync();
  }
  $('agentReset').addEventListener('click', () => { if (!busy()) reset(); });
  const lens = $('brainLens');
  new MutationObserver(() => {
    viewRevision++;
    if (lens.open) {
      const k = lens.dataset.region;
      if (k === 'projection' || Object.hasOwn(regions, k)) {
        view = k; topic = Object.hasOwn(regions, k) ? k : null;
      }
    }
    save();
  }).observe(lens, { attributes:true, attributeFilter:['open','data-region','data-body-id'] });
  function restoreDraft(turn) {
    if (turn && turn.draft !== null && turn.edits === composer.revision() && !composer.draft())
      composer.setDraft(turn.draft);
  }
  function detach(recover) {
    if (!current) return;
    const turn = current; current = null;
    turn.controller.abort(); discard(turn.id);
    if (recover) {
      if (history) retryDraft ??= turn;
      else restoreDraft(turn);
    }
  }
  function sync(on = online) {
    if (leaving) return;
    const returning = on && !online, lost = !on && online;
    online = on;
    if (lost) { stopRead(); detach(true); }
    if (!on) needsRead = !!history && (sessionUsed || !!voiceCandidate);
    if (returning) {
      void purgeRetired();
      if (needsRead) void recover();
    }
    composer.sync();
  }
  function openRegion(key) {
    if (!Object.hasOwn(regions, key) || document.querySelector('dialog[open]')) return false;
    const pin = $('regionPins')?.querySelector('[data-region="' + key + '"]');
    if (!pin || pin.disabled) return false;
    pin.click(); return lens.open;
  }
  function links(reply, r, canOpen) {
    const cells = r.cell ? [r.cell] : (Array.isArray(r.cells) ? r.cells : []);
    for (const cell of cells) {
      if (!/^[1-9]\d{0,15}$/.test(cell?.id)) continue;
      reply.addAction('打开 ' + (cell.type ? cell.type + ' · ' : '') + cell.id, () => openNeuron(cell.id));
    }
    if (r.cell && canOpen()) openNeuron(r.cell.id);
    if (Object.hasOwn(regions, r.topic)) {
      reply.addAction('探索' + regions[r.topic], () => openRegion(r.topic));
      if (r.open === r.topic && canOpen()) openRegion(r.topic);
    }
  }
  function rememberReply(r, atView) {
    if (viewRevision !== atView) return;
    focus = typeof r.focus === 'string' ? r.focus : null;
    if (Object.hasOwn(regions, r.topic)) topic = r.topic;
    else if (Object.hasOwn(regions, r.subject)) topic = r.subject;
  }
  window.addEventListener('pagehide', () => {
    leaving = true; stopRead(); detach(false);
    // Dropping a reader is not a reset. The admitted answer is still owned by the backend.
  });

  async function recover() {
    if (!history || !online || leaving || recovering || current) return;
    const owner = recovering = new AbortController();
    const read = () => history({session}, owner.signal);
    stage.toggleAttribute('data-recovering', true); composer.sync();
    try {
      let page = await read();
      // A reload can race the initial POST *before* admission. Probe briefly, never resend it.
      for (const delay of [180, 450]) {
        if (recovering !== owner) return;
        const expected=pending ?? voiceCandidate;
        if (!expected || page.active || page.items.some(row => row.turn === expected)) break;
        await new Promise(done => setTimeout(done, delay));
        if (recovering !== owner) return;
        page = await read();
      }
      if (recovering !== owner) return;
      if (voiceCandidate) {
        const found = page.active?.turn===voiceCandidate || page.items.some(row=>row.turn===voiceCandidate);
        if (found) {pending=voiceCandidate; sessionUsed=true;}
        voiceCandidate=null; save();
        if (!sessionUsed && page.present===false) {
          needsRead=false; recovering=null; stage.removeAttribute('data-recovering'); composer.sync(); return;
        }
      }
      if (page.present === false) {
        restoreDraft(retryDraft); reset({unavailable:true}); return;
      }
      pages.latest(page);
      needsRead = false; recovering = null; stage.removeAttribute('data-recovering');
      if (page.active) {
        const live = page.active;
        const same = pending === live.turn;
        pending = live.turn; if (!same) origin = viewRevision;
        save();
        // Register the read-only owner synchronously, before the composer can be enabled.
        void answer(live.turn, live.question, null, live);
      } else {
        const finished = pending && page.items.find(row => row.turn === pending);
        if (finished) rememberReply(finished.reply, origin);
        else if (pending) restoreDraft(retryDraft);
        failures = 0; pending = retryDraft = null; save();
      }
      composer.sync();
    } catch (e) {
      if (recovering !== owner) return;
      recovering = null;
      if (e instanceof AgentContextResetError) { reset({unavailable:true}); return; }
      retryRead();
    }
  }

  function visibleContext() {
    const observed=observation();
    if (observed.round === forgottenRound) {observed.round=null; observed.windows=0;}
    return {topic,view,focus,...observed};
  }
  function ask(preset = null) {
    if (!online || busy() || leaving) return;
    const draft = preset === null ? composer.draft() : null;
    const text = (preset ?? draft).trim();
    if (!text) return;
    pending = newSession(); origin = viewRevision;
    return answer(pending, text, draft);
  }
  async function answer(key, text, draft, attached = null) {
    const id = 'chat-' + key, atView = origin;
    const turn = {id, controller:new AbortController(), edits:composer.revision(), draft};
    const {signal} = turn.controller;
    const language = getLocale();
    const english = language === 'en';
    current = turn; composer.sync();
    try {
      const reply = begin(id, text);
      if (!reply || current !== turn) return;
      sessionUsed = true; save();
      if (draft !== null) composer.setDraft('');
      reply.setLanguage(english);
      if (attached?.state === 'working') reply.waiting('正在确认');
      if (attached?.partial) write(id, attached.partial);
      const receive = frame => {
        if (current !== turn || !reply.group.isConnected) return;
        if (frame.type === 'delta') write(id, frame.text);
        else if (frame.state === 'working') reply.waiting('正在确认');
      };
      let r;
      if (attached) {
        r = await follow({session, turn:key, offset:attached.offset}, receive, signal);
      } else {
        r = await stream({turn:key, session, language, ...(history ? {resumable:true} : {}), text, ...visibleContext()}, receive, signal);
      }
      if (current !== turn || !reply.group.isConnected) return;
      composer.checkPlayback(r.speech_queued===true);
      rememberReply(r, atView);
      reply.setLanguage(r.lang === 'en');
      const paged = !!pages && Number.isSafeInteger(r.history_seq);
      write(id, r.text, true, paged);
      links(reply, r, () => !attached && online && !document.hidden && composer.revision() === turn.edits &&
        viewRevision === atView && !document.querySelector('dialog[open]'));
      if (paged) pages.commit(r.history_seq, reply.group);
    } catch (e) {
      if (current !== turn) return;
      if (history && (e instanceof TypeError || ['incomplete_chat','chat_transport'].includes(e.message))) {
        detach(true); retryRead(); return; // Only reads are retried.
      }
      restoreDraft(retryDraft ?? turn);
      const notice = {key:'chat'};
      if (e instanceof AgentContextResetError) {
        current = null; reset({unavailable:true});
      } else {
        discard(id);
        if (e instanceof AgentBusyError) {
          message.info('点点还在回复上一条消息，请稍后再发。', notice);
          if (history) { current = null; pending = retryDraft = null; save(); retryRead(); }
        } else
          message.error('点点暂时没能回复，请稍后再问。', notice);
      }
    } finally {
      if (current === turn) { current = null; failures = 0; pending = retryDraft = null; save(); composer.sync(); }
    }
  }
  composer.sync();
  return {sync};
}
