import { message } from '../shared/message.js';
import { getLocale, t } from '../../shared/locale.js';

// A grant is one utterance on X2 (never the browser). A continuation is not a grant.
export function bindChatVoice(button, request, changed, {context, admitted, ended}) {
  if (!button || !request) return null;
  const dialog=document.getElementById('voiceCapture'), cancel=document.getElementById('voiceCaptureCancel');
  const title=document.getElementById('voiceCaptureTitle'), hint=document.getElementById('voiceCaptureHint');
  const phases = {listening:'聆听中', thinking:'思考中', speaking:'回答中'};
  let leaving=false, online=false, busy=false, state='offline', owner=null, previous=null;
  let version=0, timer=0, check=0;
  let playback=false, background=false;
  const active=()=>owner!==null;
  const locked=()=>active() || state==='occupied' || playback;
  const locksText=()=>active() || (!background && locked());
  const capturing=()=>active() && (state==='starting' || state==='listening');
  const send=(op,id,keep=false)=>request({op,...(id?{id}:{}),
    ...(op==='prepare' && previous ? {previous}:{}),...(op==='start'?{language:getLocale(),...(owner?.chat?{chat:owner.chat}:{})}:{})},keep);
  function paint() {
    // Being offline, blocked by typing, or playing a *text* reply is not a voice turn.
    const label=t(active() && phases[state] || '语音提问');
    const text=button.querySelector('span');
    if (text.textContent!==label) text.textContent=label;
    button.title=label; button.setAttribute('aria-label',label);
    button.setAttribute('aria-pressed',String(capturing()));
    button.disabled=!online || (active()?!capturing():(busy || locked() || state!=='idle'));
    if (capturing()) {
      dialog.dataset.state=state;
      const help=t(state==='starting'?'等 X 应声后再说话':'说完稍停，麦克风会自动关闭');
      const heading=state==='starting'?t('正在唤醒'):label;
      if (title.textContent!==heading) title.textContent=heading;
      if (hint.textContent!==help) hint.textContent=help;
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) dialog.close();
  }
  function later(ms) {
    clearTimeout(timer);
    if (online && !document.hidden) timer=setTimeout(poll,ms);
  }
  function finish(next, continuation=null) {
    const closing=owner;
    ++version; ++check; owner=null; previous=continuation; state=next;
    if (closing?.chat) ended(closing.chat.turn);
    paint(); changed(); later(next==='idle'?3000:0);
  }
  function stop() {
    const id=owner?.id || previous;
    finish('offline');
    if (id) void send('stop',id,true).catch(()=>{});
  }
  // Cancel is conditional at the server too: a late Escape cannot erase an accepted question.
  async function cancelInput() {
    if (!capturing()) return;
    const old=owner, epoch=version;
    if (!old.id) {finish('idle'); return;}
    if (old.cancelling) return;
    old.cancelling=true; ++check; clearTimeout(timer);
    try {
      const r=await send('cancel',old.id);
      if (epoch===version) {old.cancelling=false; old.confirmed=true; accept(r);}
    } catch {if (epoch===version) stop();}
  }
  function accept(result) {
    const next=result.state;
    // Terminal receipts also carry the handle: a short reply may finish between two polls.
    if (owner?.chat && result.turn===owner.chat.turn && !owner.seen) {
      owner.seen=true; admitted(result.turn);
    }
    if (['starting','listening','thinking','speaking'].includes(next)) {
      state=next; paint(); later(capturing()?240:500);
    } else if (next==='finished') {
      if (owner?.chat && !owner.seen) message.info(t('没有收到可显示的提问，请再点一次麦克风。'),{key:'chat-voice'});
      finish('idle',owner?.id);
    }
    else finish(['idle','occupied'].includes(next)?next:'offline');
  }
  async function poll() {
    if (!online || document.hidden) return;
    const epoch=version, seq=++check, old=owner;
    if (old && (!old.confirmed || old.cancelling)) return;
    try {
      const r=await send(old?'renew':'status',old?.id);
      if (epoch!==version || seq!==check) return;
      if (old) accept(r);
      else {
        const was=locksText();
        playback=r.speaking===true;
        background=r.background===true;
        state=['idle','occupied'].includes(r.state)?r.state:'offline';
        paint(); if (was!==locksText()) changed(); later(locked()?450:4000);
      }
    } catch {
      if (epoch!==version || seq!==check) return;
      if (old) stop();
      else {state='offline';paint();changed();later(playback?700:4000);}
    }
  }
  async function toggle() {
    if (button.disabled || document.hidden) return;
    if (active()) {void cancelInput(); return;}
    const epoch=++version, own=owner={id:null,confirmed:false};
    clearTimeout(timer);state='starting';paint();changed();
    try {
      const r=await send('prepare');
      if (r.state!=='reserved' || !r.id) {if (epoch===version) accept(r);return;}
      if (epoch!==version || document.hidden) {void send('stop',r.id,true).catch(()=>{});return;}
      own.id=r.id; own.chat=context(); previous=null;
      const result=await send('start',r.id);
      if (epoch!==version || own.cancelling) return;
      own.confirmed=true;accept(result);
    } catch {if (epoch===version) stop();}
  }
  function sync(on,blocked) {
    on=on && !leaving;const switched=online!==on;online=on;busy=blocked;
    if (switched && !on) stop();
    if (switched && on) later(0);
    paint();
  }
  button.hidden=false; button.addEventListener('click',toggle);
  cancel.addEventListener('click',cancelInput);
  dialog.addEventListener('cancel',e=>{e.preventDefault();void cancelInput();});
  window.addEventListener('pagehide',()=>{leaving=true;online=false;stop();});
  document.addEventListener('visibilitychange',()=>{if (document.hidden) stop(); else later(0);});
  window.addEventListener('exhibit:language',paint);
  return {sync,locksText,stop,
    checkPlayback(queued) {
      if (active() || !online) return;
      if (queued) {playback=true; background=false;}
      paint(); changed(); later(0);
    },
  };
}
