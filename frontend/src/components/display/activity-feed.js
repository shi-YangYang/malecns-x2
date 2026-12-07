import { getLocale } from '../../shared/locale.js';
import { english } from '../../shared/locale-copy.js';
// Add context only to the receipt that generated it. Wall projection mirrors this same text.
export function narrationText(part, language) {
  const en = language === 'en';
  const text = en ? english(part.text) : part.text;
  const event = part.robot_event;
  if (event?.kind === 'gesture') return (en ? 'Gesture · ' : '动作 · ') + text;
  if (event?.kind !== 'movement') return text;
  const line = (en ? 'Movement · ' : '移动 · ') + text;
  const pose = event.end_position;
  if (!pose || ![pose.forward_m, pose.left_m, pose.yaw_deg].every(Number.isFinite)) return line;
  const [f,l,h] = [pose.forward_m.toFixed(2), pose.left_m.toFixed(2), pose.yaw_deg.toFixed(0)];
  return line + (en ? `\nEnd position: forward ${f} m, left ${l} m, heading ${h}°.`
                    : `\n结束位置：前向 ${f} 米，左向 ${l} 米，朝向 ${h}°。`);
}

// A turn owns one response slot: the wait indicator, streamed text and final
// text occupy the same place. Action links are never mixed into the sentence.
function createTurnView(template, id, question, live, visitor) {
  const group = template.content.firstElementChild.cloneNode(true);
  group.dataset.requestId = id;
  group.toggleAttribute('data-arriving', live);
  const user = group.querySelector('[data-role="user"]');
  const bubble = user.querySelector('.chat-message');
  if (visitor) {bubble.dataset.verbatim = ''; bubble.translate = false;}
  bubble.textContent = question;
  const avatar = group.querySelector('.pip-avatar');
  const author = group.querySelector('.guide-by');
  const waiting = group.querySelector('.chat-pending');
  const waitLabel = waiting.querySelector('.waiting-label');
  const ink = group.querySelector('.chat-ink');
  const visible = document.createTextNode('');
  const spoken = group.querySelector('.chat-verbatim');
  const actions = group.querySelector('.chat-actions');
  ink.append(visible);
  avatar.setAttribute('aria-label', visitor ? '点点' : '果蝇');
  author.textContent = visitor ? '果蝇 · 点点' : '动作旁白';
  waitLabel.textContent = visitor ? '思考中' : '等待回应';

  return {
    group, visible, spoken,
    restoreQuestion(text) { if (visitor && typeof text === 'string' && bubble.textContent !== text) bubble.textContent = text; },
    setLanguage(english) {
      ink.lang = spoken.lang = english ? 'en' : 'zh-CN';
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
  let typingTimer = 0, clearedRound = null;
  let narrating = false, notifyTyping;
  function updateTyping(active = [...turns.values()].some(t => t.pending.length > 0)) {
    if (narrating === active) return;
    narrating = active; notifyTyping?.(active);
  }
  function atChatEnd() {
    return chat.scrollHeight - chat.clientHeight - chat.scrollTop < 24;
  }
  function beginTurn(id, cue, live = false, prompt = null, before = null) {
    if (!chat || !id || id === clearedRound || turns.has(id)) return;
    const follow = atChatEnd(), action = labelFor(cue);
    const question = prompt ?? (action ? '发出指令【' + action + '】' : '发出动作指令');
    const view = createTurnView(template, id, question, live, prompt !== null);
    turns.set(id, {view, language:getLocale(), seen: new Set(), pending: [], awaitingReply: prompt !== null});
    welcome.hidden = true;
    chat.insertBefore(view.group, before);
    if (prompt === null) trimHistory();
    if (follow && !before) chat.scrollTop = chat.scrollHeight;
    return view;
  }
  // Count settled turns only. Busy control-screen narration must not evict a live reply.
  function trimHistory() {
    const recorded = [...turns].filter(([, turn]) => !turn.awaitingReply && !turn.paged);
    for (const [id] of recorded.slice(0, -8)) discardTurn(id);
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
    updateTyping(more);
  }
  function appendNarration(id, part, fromSnapshot = false) {
    const turn = turns.get(id);
    if (!turn || !part.text) return;
    const key = part.time + ':' + part.text;
    if (turn.seen.has(key)) return;
    // A separate narration event is a new paragraph in the same turn;
    // provider deltas in writeReply are fragments, never paragraph boundaries.
    const phrase = (turn.seen.size ? '\n\n' : '') + narrationText(part, turn.language);
    turn.seen.add(key);
    turn.view.spoken.append(document.createTextNode(phrase));
    turn.pending.push(...phrase);
    if (fromSnapshot) {
      const follow = atChatEnd();
      turn.view.visible.appendData(turn.pending.splice(0).join(''));
      turn.view.showText(false);
      if (follow) chat.scrollTop = chat.scrollHeight;
    } else if (!typingTimer) { paintChat(); return; }
    updateTyping();
  }
  // The provider already streams: paint incoming text without a second typing timer.
  function writeReply(id, text, final = false, paged = false) {
    const turn = turns.get(id);
    if (!turn || (!final && !text)) return;
    const {view} = turn;
    const follow = atChatEnd();
    if (final) {
      if (view.visible.data !== text) view.visible.data = text;
      view.spoken.textContent = text;
      // Count from completion for retention; the DOM keeps the original reading order.
      if (turn.awaitingReply) { turn.awaitingReply = false; turn.paged = paged; turns.delete(id); turns.set(id, turn); }
      trimHistory();
    } else view.visible.appendData(text);
    if (final || text.trim()) view.showText(!final);
    if (follow) chat.scrollTop = chat.scrollHeight;
  }
  function historical(record, before) {
    const id = 'chat-' + record.turn;
    const existing = turns.get(id);
    if (existing) {existing.view.restoreQuestion(record.question);return existing.view;}
    const view = beginTurn(id, null, false, record.question, before);
    view.group.setAttribute('aria-live', 'off');
    view.setLanguage(record.reply.lang === 'en');
    const turn = turns.get(id);
    turn.awaitingReply = false; turn.paged = true;
    view.visible.data = view.spoken.textContent = record.reply.text;
    view.showText(false);
    return view;
  }
  function discardTurn(id) {
    const turn = turns.get(id);
    if (!turn) return;
    turn.view.group.remove();
    turns.delete(id);
    if (turn.pending.length) updateTyping();
    if (!turns.size) welcome.hidden = false;
  }
  function clearVisitorTurns() {
    for (const id of turns.keys()) if (id.startsWith('chat-')) discardTurn(id);
  }
  function clearAll(round) {
    // A reconnect snapshot for the round we just cleared is not a new turn.
    clearedRound = round;
    clearTimeout(typingTimer); typingTimer = 0;
    turns.clear(); chat.replaceChildren(); welcome.hidden = false;
    updateTyping(false);
  }
  // Wall-only replica of published turns. It has no handlers, input or Agent session.
  const cards=new Map();
  function projectTranscript({rows,anchor,scroll,bottom}){
    const next=new Set(rows.map(r=>r[0]));
    for(const [id,view] of cards)if(!next.has(id)){view.group.remove();cards.delete(id);}
    let before=null;
    for(const [id,question,answer,lang,waiting] of rows.slice().reverse()){
      let view=cards.get(id);
      if(!view){
        view=createTurnView(template,id,question,false,id.startsWith('chat-'));cards.set(id,view);
      }
      if(view.group.parentElement!==chat||view.group.nextElementSibling!==before)chat.insertBefore(view.group,before);
      view.restoreQuestion(question);
      before=view.group;view.setLanguage(lang==='en');
      if(!waiting){
        if(view.visible.data!==answer)view.visible.data=answer;
        if(view.spoken.textContent!==answer)view.spoken.textContent=answer;
        view.showText(false);
      }
    }
    welcome.hidden=!!rows.length;
    const mark=cards.get(anchor)?.group.getBoundingClientRect();
    if(bottom)chat.scrollTop=chat.scrollHeight;
    else if(mark)chat.scrollTop+=mark.top-chat.getBoundingClientRect().top+mark.height*scroll;
  }
  return { projectTranscript, beginTurn, appendNarration, writeReply, historical, discardTurn, clearVisitorTurns, clearAll,
    onNarrating(listener) { notifyTyping = listener; listener(narrating); },
    destroy: () => clearTimeout(typingTimer) };
}
