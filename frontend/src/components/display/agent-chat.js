// Only the display owns a composer. View navigation and action suggestions are distinct.
import { message } from '../shared/message.js';
const $ = id => document.getElementById(id);
const regions = {left:'左视叶', right:'右视叶', central:'中央脑', vnc:'腹神经索'};
const englishRegions = {left:'left optic lobe', right:'right optic lobe', central:'central brain', vnc:'ventral nerve cord'};

// Starters and keyboard submissions take exactly the same path as the send button.
function bindComposer(form) {
  const input = $('agentPrompt'), send = $('agentSend');
  const starters = [...$('chatWelcome').querySelectorAll('.starter-prompt')];
  let online = false, busy = false, composing = false;
  function sync(on = online, working = busy) {
    online = on; busy = working;
    input.disabled = !online;
    const hasDraft = !!input.value.trim();
    send.disabled = !online || busy || composing || !hasDraft;
    for (const button of starters) button.disabled = !online || busy || composing || hasDraft;
    form.setAttribute('aria-busy', String(busy));
  }
  function fit() {
    input.style.removeProperty('height');
    if (input.value) input.style.height = input.scrollHeight + 'px';
  }
  function setDraft(text) {
    input.value = text;
    fit(); sync();
  }
  for (const button of starters) {
    button.addEventListener('click', e => {
      if (button.disabled) return;
      setDraft(button.textContent.trim());
      if (!e.detail) input.focus({preventScroll:true});
      form.requestSubmit(send);
    });
  }
  input.addEventListener('input', () => { fit(); sync(); });
  window.addEventListener('resize', fit);
  input.parentElement.addEventListener('click', e => {
    if (e.target === e.currentTarget && !input.disabled) input.focus();
  });
  input.addEventListener('compositionstart', () => { composing = true; sync(); });
  input.addEventListener('compositionend', () => { composing = false; sync(); });
  input.addEventListener('keydown', e => {
    if (e.key !== 'Enter' || e.shiftKey || e.isComposing || composing || e.keyCode === 229) return;
    e.preventDefault();
    if (!e.repeat && !send.disabled) form.requestSubmit(send);
  });
  return {sync, setDraft, canSend: () => online && !busy && !composing,
    draft: () => input.value.trim(), isDrafting: () => !!input.value};
}

export function bindAgentChat({stream, begin, write, observation, openNeuron, clearChat, discard}) {
  const form = $('agentForm');
  if (!form) return null;
  const composer = bindComposer(form);
  let online = false, busy = false, topic = null, history = [], lastUse = 0, idleTimer = 0;
  let view = null, focus = null, forgottenRound = null, viewRevision = 0, current = null;
  function forget() {
    if (busy) return;
    forgottenRound = observation().round;
    topic = view = focus = null; history = []; lastUse = 0; clearChat();
  }
  function touch() {
    if (!busy && lastUse && Date.now() - lastUse >= 180000) forget();
    lastUse = Date.now(); clearTimeout(idleTimer); idleTimer = setTimeout(forget, 180000);
  }
  const lens = $('brainLens');
  new MutationObserver(() => {
    if (!lens.open) return;
    const k = lens.dataset.region;
    if (k === 'projection' || Object.hasOwn(regions, k)) {
      touch(); viewRevision++; view = k; topic = Object.hasOwn(regions, k) ? k : null;
    }
  }).observe(lens, { attributes: true, attributeFilter: ['open', 'data-region'] });
  function sync(on = online) {
    if (!on) current?.abort();
    online = on; composer.sync(on, busy);
  }
  function openRegion(key) {
    if (!Object.hasOwn(regions, key) || document.querySelector('dialog[open]')) return false;
    const pin = $('regionPins')?.querySelector('[data-region="' + key + '"]');
    if (!pin || pin.disabled) return false;
    pin.click(); return lens.open;
  }
  window.addEventListener('pagehide', () => current?.abort());
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const text = composer.draft();
    if (!composer.canSend() || !text) return;
    const enGuess = /[a-z]/i.test(text) && !/[\u3400-\u9fff]/.test(text);
    touch();
    const id = 'chat-' + crypto.randomUUID(), reply = begin(id, text), atView = viewRevision;
    if (!reply) return;
    const controller = new AbortController();
    current = controller; busy = true; sync(); composer.setDraft('');
    if (enGuess) { reply.setLanguage(true); reply.waiting('Thinking'); }
    try {
      const observed = observation();
      if (observed.round === forgottenRound) { observed.round = null; observed.windows = 0; }
      const r = await stream({turn:id.slice(5).replaceAll('-', ''), text, topic, view, history, focus, ...observed}, frame => {
        if (controller.signal.aborted || !reply.group.isConnected) return;
        if (frame.type === 'delta') write(id, frame.text);
        else if (frame.state === 'working') reply.waiting(enGuess ? 'Checking the exhibit' : '正在确认');
      }, controller.signal);
      if (!reply.group.isConnected || controller.signal.aborted) { discard(id); return; }
      focus = typeof r.focus === 'string' ? r.focus : null;
      if (Object.hasOwn(regions, r.subject)) topic = r.subject;
      const en = r.lang === 'en';
      reply.setLanguage(en);
      write(id, r.text, true);
      // The question label on a tool receipt is not what the visitor typed.
      history.push({role:'user', content:text}); history = history.slice(-2);
      const canOpen = () => online && !document.hidden && !composer.isDrafting() &&
        viewRevision === atView && !document.querySelector('dialog[open]');
      const cells = r.cell ? [r.cell] : (Array.isArray(r.cells) ? r.cells : []);
      for (const cell of cells) {
        if (!/^[1-9]\d{0,15}$/.test(cell?.id)) continue;
        reply.addAction((en ? 'Open ' : '打开 ') + (cell.type ? cell.type + ' · ' : '') + cell.id, () => openNeuron(cell.id));
      }
      if (r.cell && canOpen()) openNeuron(r.cell.id);
      if (Object.hasOwn(regions, r.topic)) {
        topic = r.topic;
        reply.addAction(en ? 'Explore the ' + englishRegions[topic] : '探索' + regions[topic], () => openRegion(r.topic));
        if (r.open === r.topic && canOpen()) openRegion(r.topic);
      }
    } catch {
      if (!reply.group.isConnected) return;
      discard(id);
      if (!controller.signal.aborted) message.error(enGuess ? 'No reply from Pip. Try again when the connection is back.' : '点点暂时没能回复，请稍后再问。', {key:'chat', lang:enGuess ? 'en' : 'zh-CN'});
    } finally {
      current = null; touch(); busy = false; sync();
    }
  });
  return {sync};
}
