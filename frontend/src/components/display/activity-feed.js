// A turn owns one response slot: the wait indicator, streamed text and final
// text occupy the same place. Action links are never mixed into the sentence.
function createTurnView(template, id, question, live, visitor) {
  const group = template.content.firstElementChild.cloneNode(true);
  group.dataset.requestId = id;
  group.toggleAttribute('data-arriving', live);
  const user = group.querySelector('[data-role="user"]');
  user.querySelector('.chat-message').textContent = question;
  const avatar = group.querySelector('.pip-avatar');
  const waiting = group.querySelector('.chat-pending');
  const waitLabel = waiting.querySelector('.waiting-label');
  const ink = group.querySelector('.chat-ink');
  const visible = document.createTextNode('');
  const spoken = group.querySelector('.chat-verbatim');
  const actions = group.querySelector('.chat-actions');
  ink.append(visible);
  avatar.setAttribute('aria-label', visitor ? '点点' : '果蝇');
  waitLabel.textContent = visitor ? '思考中' : '等待回应';

  return {
    group, visible, spoken,
    setLanguage(english) {
      group.lang = english ? 'en' : 'zh-CN';
      user.querySelector('.chat-by').textContent = english ? 'You' : '你';
      avatar.setAttribute('aria-label', english ? 'Pip' : '点点');
    },
    waiting(label) {
      if (!waiting.hidden) waitLabel.textContent = label;
    },
    showText(streaming) {
      waiting.hidden = true;
      ink.hidden = false;
      ink.classList.toggle('is-streaming', streaming);
    },
    addAction(label, activate) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'agent-look';
      button.textContent = label;
      button.addEventListener('click', activate);
      actions.append(button);
    },
  };
}

export function createActivityFeed(chat, labelFor) {
  const turns = new Map(),
    reducedTyping = matchMedia('(prefers-reduced-motion: reduce)');
  const welcome = document.getElementById('chatWelcome');
  const template = document.getElementById('chatTurnTemplate');
  let typingTimer = 0;
  function atChatEnd() {
    return chat.scrollHeight - chat.clientHeight - chat.scrollTop < 24;
  }
  function beginTurn(id, cue, live = false, prompt = null) {
    if (!chat || !id || turns.has(id)) return;
    const follow = atChatEnd(), action = labelFor(cue);
    const question = prompt ?? (action ? '发出指令【' + action + '】' : '发出动作指令');
    const view = createTurnView(template, id, question, live, prompt !== null);
    turns.set(id, {view, seen: new Set(), pending: []});
    welcome.hidden = true;
    chat.append(view.group);
    if (prompt === null) trimHistory();
    if (follow) chat.scrollTop = chat.scrollHeight;
    return view;
  }
  // A pending question may fail; only a recorded turn can evict earlier conversation.
  function trimHistory() {
    while (turns.size > 8) discardTurn(turns.keys().next().value);
  }
  function paintChat() {
    typingTimer = 0;
    const follow = atChatEnd(), instant = reducedTyping.matches || document.hidden;
    let more = false;
    for (const {view, pending} of turns.values()) {
      if (!pending.length) continue;
      const n = instant ? pending.length : Math.ceil(pending.length / 18);
      view.visible.appendData(pending.splice(0, n).join(''));
      view.showText(pending.length > 0);
      if (pending.length) more = true;
    }
    if (follow) chat.scrollTop = chat.scrollHeight;
    if (more) typingTimer = setTimeout(paintChat, 30);
  }
  function appendNarration(id, part, fromSnapshot = false) {
    const turn = turns.get(id);
    if (!turn || !part.text) return;
    const key = part.time + ':' + part.text;
    if (turn.seen.has(key)) return;
    turn.seen.add(key);
    if (id.startsWith('chat-')) trimHistory();
    // Announce the whole phrase, not one update per painted character.
    turn.view.spoken.append(document.createTextNode(part.text));
    turn.pending.push(...part.text);
    if (fromSnapshot) {
      const follow = atChatEnd();
      turn.view.visible.appendData(turn.pending.splice(0).join(''));
      turn.view.showText(false);
      if (follow) chat.scrollTop = chat.scrollHeight;
    } else if (!typingTimer) paintChat();
  }
  // The provider already streams: paint incoming text without a second typing timer.
  function writeReply(id, text, final = false) {
    const view = turns.get(id)?.view;
    if (!view || (!final && !text)) return;
    const follow = atChatEnd();
    if (final) {
      if (view.visible.data !== text) view.visible.data = text;
      view.spoken.textContent = text;
      trimHistory();
    } else view.visible.appendData(text);
    if (final || text.trim()) view.showText(!final);
    if (follow) chat.scrollTop = chat.scrollHeight;
  }
  function discardTurn(id) {
    if (!turns.has(id)) return;
    turns.get(id).view.group.remove();
    turns.delete(id);
    if (!turns.size) welcome.hidden = false;
  }
  function clearVisitorTurns() {
    for (const id of turns.keys()) if (id.startsWith('chat-')) discardTurn(id);
  }
  return { beginTurn, appendNarration, writeReply, discardTurn, clearVisitorTurns, destroy: () => clearTimeout(typingTimer) };
}
