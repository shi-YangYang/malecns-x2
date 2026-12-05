// Visitor input is inert on both screens. Only the player control screen can hand ownership back.
import {getLocale, t} from '../../shared/locale.js';
import {message} from '../shared/message.js';

const phases = {
  observing:'正在观察', thinking:'正在想下一步', waiting:'安静观察', move:'正在移动', gesture:'正在表演',
  expression:'正在做表情', speak:'点点播报', share:'点点播报', subtitle:'点点字幕', unavailable:'暂时连不上模型，稍后再试',
};

export function bindOperationMode(client) {
  const button=document.querySelector('#operationSwitch'), dialog=document.querySelector('#operationDialog');
  const note=document.querySelector('#operationNote'), phase=note.querySelector('strong'), caption=note.querySelector('span');
  const lockables=button ? document.querySelectorAll('.pilot-bank,.camera-tools > :not(#operationSwitch),.camera-frame') :
                           document.querySelectorAll('main.shell');
  const prior=new Map();
  let current, busy=false, online=false, locked=false, owner=null, heartbeat=false;
  const key='pip.control.autonomy';
  function render() {
    if(button) {
      const free=current?.mode==='free';
      button.textContent=t(free?'切回人工':'自由 Agent');
      button.setAttribute('aria-pressed',String(free));
      button.title=t(free?'切回人工':'当前为人工模式，切换到自由 Agent');
      button.disabled=!online||!current||busy;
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
      if(free) {
        document.querySelectorAll('dialog[open]').forEach(d=>d.close());
        if(document.activeElement instanceof HTMLElement)document.activeElement.blur();
        for (const el of lockables) {prior.set(el,el.inert);el.inert=true;}
      } else {
        for(const [el,was] of prior)el.inert=was;
        prior.clear();
        owner=null;
        if(button) sessionStorage.removeItem(key);
      }
      note.hidden=!free;
    }
    if(button && free && !owner) {
      try {const saved=JSON.parse(sessionStorage.getItem(key));if(saved?.revision===current.revision)owner=saved;} catch {}
    }
    render();
  }
  // Includes window shortcuts, native top-layer dialogs and pointer capture, not just CSS styling.
  for(const type of ['pointerdown','pointerup','click','dblclick','keydown','beforeinput','wheel','contextmenu','touchstart']) {
    window.addEventListener(type,e=>{
      if(!locked||button&&e.composedPath().includes(button)||e.key==='Tab')return;
      e.preventDefault();e.stopImmediatePropagation();
    },{capture:true,passive:false});
  }
  async function change(mode) {
    if(!current||busy)return;
    busy=true;render();
    try {
      const {owner:ticket,...next}=await client.post('operation-mode',{mode,revision:current.revision,
        ...(mode==='free'?{language:getLocale(),supervised:true}:{})});
      if(ticket){owner={revision:next.revision,owner:ticket};sessionStorage.setItem(key,JSON.stringify(owner));}
      if(dialog?.open)dialog.close();
      // SSE is authoritative; never unlock from a delayed HTTP response.
    } catch(e) {message.error(t(e.message),{key:'operation'});}
    finally {busy=false;render();}
  }
  button?.addEventListener('click',()=>locked?change('manual'):dialog.showModal());
  dialog?.querySelector('[data-enable]')?.addEventListener('click',()=>change('free'));
  dialog?.querySelector('[data-cancel]')?.addEventListener('click',()=>dialog.close());
  if(button) setInterval(async()=>{
    if(!owner||!locked||!online||document.hidden||heartbeat||owner.revision!==current.revision)return;
    heartbeat=true;
    try {await client.post('operation-lease',owner);} catch {/* Only the server decides when the lease is over. */}
    finally{heartbeat=false;}
  },4000);
  window.addEventListener('exhibit:language',render);
  return sync;
}
