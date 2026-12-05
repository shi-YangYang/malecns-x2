// Body controls belong to one operator. The atlas, chat and navigation stay independent.
import {getLocale, t} from '../../shared/locale.js';
import {message} from '../shared/message.js';

const phases = {
  observing:'正在观察', thinking:'正在想下一步', waiting:'安静观察', move:'正在移动', gesture:'正在表演',
  expression:'正在做表情', speak:'点点播报', share:'点点播报', subtitle:'点点字幕', unavailable:'暂时连不上模型，稍后再试',
};

export function bindOperationMode(client) {
  const button=document.querySelector('#operationSwitch'), dialog=document.querySelector('#operationDialog');
  const note=document.querySelector('#operationNote'), phase=note.querySelector('strong'), caption=note.querySelector('span');
  const bank=document.querySelector('.pilot-bank'), mask=document.querySelector('#manualMask');
  const interactive=location.pathname!=='/wall';
  let current, busy=false, online=false, locked=false, owner=null, heartbeat=false;
  const key='pip.control.autonomy';
  function render() {
    if(button) {
      const free=current?.mode==='free';
      button.textContent=t(free?'切回人工':'自由 Agent');
      button.setAttribute('aria-pressed',String(free));
      button.title=t(free?'切回人工':'当前为人工模式，切换到自由 Agent');
      button.disabled=!online||!current||busy;
      for(const action of dialog.querySelectorAll('button'))action.disabled=busy;
    }
    if (!locked) return;
    const title=t('点点自主中')+' · '+t(phases[current.phase]||'正在观察');
    if(phase.textContent!==title) phase.textContent=title;
    if(caption.textContent!==current.caption) caption.textContent=current.caption||'';
  }
  function sync(operation, connected) {
    current=operation; online=connected;
    client.setRevision(operation?.revision);
    const free=operation?.mode==='free';
    if (free!==locked) {
      locked=free;document.body.toggleAttribute('data-autonomous',free);
      if(bank) {
        for(const el of bank.querySelectorAll(':scope > .pad,:scope > .direction-well'))el.inert=free;
        mask.hidden=!free;
      }
      if(free && dialog?.open) dialog.close();
      if(!free) {
        owner=null;
        if(interactive) sessionStorage.removeItem(key);
      }
      note.hidden=!free;
    }
    if(interactive && free && owner?.revision!==current.revision) {
      try {const saved=JSON.parse(sessionStorage.getItem(key));if(saved?.revision===current.revision)owner=saved;} catch {}
    }
    render();
  }
  async function change(mode) {
    if(!current||busy)return;
    const revision=current.revision;
    busy=true;render();
    try {
      const {owner:ticket,...next}=await client.post('operation-mode',{mode,revision:current.revision,
        ...(mode==='free'?{language:getLocale(),supervised:true}:{})});
      if(ticket && (current.revision===revision || current.revision===next.revision)){
        owner={revision:next.revision,owner:ticket};sessionStorage.setItem(key,JSON.stringify(owner));
      }
      if(dialog?.open)dialog.close();
      // SSE is authoritative; never unlock from a delayed HTTP response.
    } catch(e) {message.error(t(e.message),{key:'operation'});}
    finally {busy=false;render();}
  }
  button?.addEventListener('click',()=>locked?change('manual'):dialog.showModal());
  dialog?.querySelector('[data-enable]')?.addEventListener('click',()=>change('free'));
  for(const el of dialog?.querySelectorAll('[data-cancel],[data-close]')||[])el.addEventListener('click',()=>dialog.close());
  dialog?.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
  dialog?.addEventListener('close',()=>button.focus({preventScroll:true}));
  // Only the same supervised tab has this ephemeral owner ticket. The public wall never renews it.
  if(interactive) setInterval(async()=>{
    if(!owner||!locked||!online||document.hidden||heartbeat||owner.revision!==current.revision)return;
    heartbeat=true;
    try {await client.post(button?'operation-lease':'agent/operation-lease',owner);} catch {/* The server alone expires the lease. */}
    finally{heartbeat=false;}
  },4000);
  window.addEventListener('exhibit:language',render);
  return sync;
}
