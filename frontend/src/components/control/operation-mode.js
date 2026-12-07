// Body controls belong to one operator. The atlas, chat and navigation stay independent.
import {t} from '../../shared/locale.js';
import {bindOperatorSettings} from './operator-settings.js';

const phases = {
  observing:'正在观察', thinking:'正在想下一步', waiting:'安静观察', move:'正在移动', gesture:'正在表演',
  expression:'正在做表情', speak:'点点播报', share:'点点播报', subtitle:'点点字幕', unavailable:'暂时连不上模型，稍后再试',
};

export function bindOperationMode(client) {
  const button=document.querySelector('#operationSwitch');
  const note=document.querySelector('#operationNote'), phase=note.querySelector('strong'), caption=note.querySelector('span');
  const bank=document.querySelector('.pilot-bank'), mask=document.querySelector('#manualMask');
  const interactive=location.pathname!=='/wall';
  let current, online=false, locked=false, owner=null, heartbeat=false;
  const key='pip.control.autonomy';
  const settings=bindOperatorSettings(client,(previous, revision, ticket)=>{
    if(current?.revision===previous || current?.revision===revision) {
      owner={revision,owner:ticket};sessionStorage.setItem(key,JSON.stringify(owner));
    }
  });
  function render() {
    if (!locked) return;
    const title=t('点点自主中')+' · '+t(phases[current.phase]||'正在观察');
    if(phase.textContent!==title) phase.textContent=title;
    if(caption.textContent!==current.caption) caption.textContent=current.caption||'';
  }
  function sync(operation, connected, session, ready, walking, version) {
    current=operation; online=connected;
    settings(operation,connected,session,ready,walking,version);
    client.setRevision(operation?.revision);
    const free=operation?.mode==='free';
    if (free!==locked) {
      locked=free;document.body.toggleAttribute('data-autonomous',free);
      if(bank) {
        for(const el of bank.querySelectorAll(':scope > .pad,:scope > .direction-well'))el.inert=free;
        mask.hidden=!free;
      }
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
