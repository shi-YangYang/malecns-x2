export function createActivityFeed(chat, labelFor) {
  // A turn starts on the server's accepted stimulus. Its narration arrives in
  // pieces on the existing SSE stream, not as one bubble per simulator event.
  const turns = new Map(),
    reducedTyping = matchMedia('(prefers-reduced-motion: reduce)');
  const empty = chat?.querySelector('.chat-empty');
  let typingTimer = 0;
  function atChatEnd() {
    return chat.scrollHeight - chat.clientHeight - chat.scrollTop < 24;
  }
  function chatEntry(role, who) {
    const row = document.createElement('div'),
      name = document.createElement('span'),
      body = document.createElement('p');
    row.className = 'chat-entry';
    row.dataset.role = role;
    name.className = 'chat-by';
    name.textContent = who;
    body.className = 'chat-message';
    row.append(name, body);
    return { row, body };
  }
  function beginTurn(id, cue, live = false, prompt = null) {
    if (!chat || !id || turns.has(id)) return;
    const follow = atChatEnd(),
      group = document.createElement('div');
    group.className = 'chat-turn';
    group.dataset.requestId = id;
    if (live) group.setAttribute('data-arriving', '');
    const user = chatEntry('user', '你'),
      fly = chatEntry('assistant', prompt === null ? '果蝇' : '点点 · Pip');
    const action = labelFor(cue);
    user.body.textContent = prompt ?? (action ? '发出指令【' + action + '】' : '发出动作指令');
    const ink = document.createElement('span'),
      visible = document.createTextNode(''),
      spoken = document.createElement('span');
    ink.className = 'chat-ink';
    ink.setAttribute('aria-hidden', 'true');
    ink.append(visible);
    spoken.className = 'chat-verbatim';
    fly.body.append(ink, spoken);
    group.append(user.row, fly.row);
    turns.set(id, { group, ink, visible, spoken, seen: new Set(), pending: [] });
    empty?.remove();
    chat.append(group);
    if (prompt === null) trimHistory();
    if (follow) chat.scrollTop = chat.scrollHeight;
    return group;
  }
  // A pending question may fail; only a recorded turn can evict earlier conversation.
  function trimHistory() {
    while (turns.size > 8) discardTurn(turns.keys().next().value);
  }
  function paintChat() {
    typingTimer = 0;
    const follow = atChatEnd(),
      instant = reducedTyping.matches || document.hidden;
    let more = false;
    for (const turn of turns.values()) {
      const q = turn.pending;
      if (!q.length) continue;
      // Drain bursts faster without delaying incoming data or the control page.
      const n = instant ? q.length : Math.ceil(q.length / 18);
      turn.visible.appendData(q.splice(0, n).join(''));
      turn.ink.classList.toggle('is-streaming', q.length > 0);
      if (q.length) more = true;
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
    // Announce each received phrase once, not once per painted character.
    turn.spoken.append(document.createTextNode(part.text));
    turn.pending.push(...part.text);
    if (fromSnapshot) {
      const follow = atChatEnd();
      turn.visible.appendData(turn.pending.splice(0).join(''));
      turn.ink.classList.remove('is-streaming');
      if (follow) chat.scrollTop = chat.scrollHeight;
    } else if (!typingTimer) paintChat();
  }
  // Cloud text is already streamed: paint what arrived, without a second typing queue.
  function writeReply(id, text, final = false) {
    const turn = turns.get(id);
    if (!turn) return;
    const follow = atChatEnd();
    if (final) {
      if (turn.visible.data !== text) turn.visible.data = text;
      turn.spoken.textContent = text; // One screen reader announcement, not one per token.
      trimHistory();
    } else turn.visible.appendData(text);
    turn.ink.classList.toggle('is-streaming', !final);
    if (follow) chat.scrollTop = chat.scrollHeight;
  }
  function discardTurn(id) {
    if (!turns.has(id)) return;
    turns.get(id).group.remove();
    turns.delete(id);
    if (!turns.size && empty) chat.append(empty);
  }
  function clearVisitorTurns() {
    for (const id of turns.keys()) if (id.startsWith('chat-')) discardTurn(id);
  }
  return { beginTurn, appendNarration, writeReply, discardTurn, clearVisitorTurns, destroy: () => clearTimeout(typingTimer) };
}
