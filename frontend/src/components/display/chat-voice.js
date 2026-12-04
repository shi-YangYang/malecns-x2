import { getLocale, t } from '../../shared/locale.js';

// A grant is one utterance on X2 (never the browser). A continuation is not a grant.
export function bindChatVoice(button, request, changed) {
  if (!button || !request) return null;
  const dialog=document.getElementById('voiceCapture'), cancel=document.getElementById('voiceCaptureCancel');
  const title=document.getElementById('voiceCaptureTitle'), hint=document.getElementById('voiceCaptureHint');
  const states = {idle:'语音提问', offline:'语音未连接', occupied:'语音使用中', starting:'正在唤醒',
    listening:'正在聆听', thinking:'点点在想', speaking:'点点在说'};
  let leaving=false, online=false, busy=false, state='offline', owner=null, previous=null;
  let version=0, timer=0, check=0;
  const active=()=>owner!==null;
  const capturing=()=>active() && (state==='starting' || state==='listening');
  const send=(op,id,keep=false)=>request({op,...(id?{id}:{}),
    ...(op==='prepare' && previous ? {previous}:{}),...(op==='start'?{language:getLocale()}:{})},keep);
  function paint() {
    const label=t(states[state] || states.offline);
    const text=button.querySelector('span');
    if (text.textContent!==label) text.textContent=label;
    button.title=label; button.setAttribute('aria-label',label);
    button.setAttribute('aria-pressed',String(capturing()));
    button.disabled=!online || (active()?!capturing():(busy || state!=='idle'));
    if (capturing()) {
      dialog.dataset.state=state;
      const help=t(state==='starting'?'等点点应声后再说话':'说完稍停，麦克风会自动关闭');
      if (title.textContent!==label) title.textContent=label;
      if (hint.textContent!==help) hint.textContent=help;
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) dialog.close();
  }
  function later(ms) {
    clearTimeout(timer);
    if (online && !document.hidden) timer=setTimeout(poll,ms);
  }
  function finish(next, continuation=null) {
    ++version; ++check; owner=null; previous=continuation; state=next;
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
      if (epoch===version) {old.cancelling=false; old.confirmed=true; accept(r.state);}
    } catch {if (epoch===version) stop();}
  }
  function accept(next) {
    if (['starting','listening','thinking','speaking'].includes(next)) {
      state=next; paint(); later(capturing()?240:500);
    } else if (next==='finished') finish('idle',owner?.id);
    else finish(['idle','occupied'].includes(next)?next:'offline');
  }
  async function poll() {
    if (!online || document.hidden) return;
    const epoch=version, seq=++check, old=owner;
    if (old && (!old.confirmed || old.cancelling)) return;
    try {
      const r=await send(old?'renew':'status',old?.id);
      if (epoch!==version || seq!==check) return;
      if (old) accept(r.state);
      else {state=['idle','occupied'].includes(r.state)?r.state:'offline'; paint(); later(4000);}
    } catch {
      if (epoch!==version || seq!==check) return;
      if (old) stop(); else {state='offline';paint();later(4000);}
    }
  }
  async function toggle() {
    if (button.disabled || document.hidden) return;
    if (active()) {void cancelInput(); return;}
    const epoch=++version, own=owner={id:null,confirmed:false};
    clearTimeout(timer);state='starting';paint();changed();
    try {
      const r=await send('prepare');
      if (r.state!=='reserved' || !r.id) {if (epoch===version) accept(r.state);return;}
      if (epoch!==version || document.hidden) {void send('stop',r.id,true).catch(()=>{});return;}
      own.id=r.id; previous=null;
      const result=await send('start',r.id);
      if (epoch!==version || own.cancelling) return;
      own.confirmed=true;accept(result.state);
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
  return {sync,active,stop};
}
