// Contacts describe the stick; one leased request owns the entire vector.
const arrows={ArrowUp:'forward',ArrowDown:'backward',ArrowLeft:'left',ArrowRight:'right'};
const opposite={forward:'backward',backward:'forward',left:'right',right:'left'};
export function bindDrivePad(grid,{canPress,press,renew,release,renewMs,buttonFor,arrowsEnabled=true,onEnd}) {
  if(!grid)return null;
  const contacts=new Map();
  const uuid=()=>crypto.randomUUID().replaceAll('-','');
  const button=buttonFor??(e=>e.target.closest?.('#baseActions button[data-cue]'));
  let held=null;
  function sendRelease(h){release(h).catch(()=>{});}
  function retire(cause){
    const h=held;if(!h)return;
    held=null;clearTimeout(h.timer);h.cause=cause;sendRelease(h);onEnd?.(h);
  }
  function drop(key){
    const c=contacts.get(key);if(!c)return;
    contacts.delete(key);delete c.b.dataset.held;
    if(c.pointer!=null&&c.b.hasPointerCapture(c.pointer))c.b.releasePointerCapture(c.pointer);
  }
  function end(id,cause='system_end'){
    if(id&&held?.id!==id)return;
    for(const key of [...contacts.keys()])drop(key);
    retire(cause);
  }
  async function pulse(h){
    if(held!==h)return;
    const start=performance.now();
    try{
      if(!(await renew(h,++h.seq)).live){end(h.id,'renew_denied');return;}
      if(held===h)h.timer=setTimeout(()=>pulse(h),Math.max(0,renewMs-(performance.now()-start)));
    }catch{end(h.id,'renew_failed');}
  }
  function reconcile(cause){
    retire(contacts.size?'direction_change':cause);
    if(!contacts.size)return;
    const buttons=[...contacts.values()].map(c=>c.b), keys=buttons.map(b=>b.dataset.cue);
    const cue=keys.length===2?[keys.find(k=>k==='forward'||k==='backward'),keys.find(k=>k==='left'||k==='right')].join('_'):keys[0];
    const h=held={b:buttons[0],id:uuid(),grip:uuid(),cue,seq:0,timer:0};
    press(h).then(()=>{
      if(held!==h){sendRelease(h);return;} // Late admission never revives released contacts.
      pulse(h);
    }).catch(()=>end(h.id,'press_failed'));
  }
  function start(b,key,pointer){
    if(contacts.has(key)||!canPress(b))return false;
    for(const c of contacts.values()){
      if(!arrowsEnabled||c.b===b||c.b.dataset.cue===opposite[b.dataset.cue])return false;
    }
    if(pointer!=null){try{b.setPointerCapture(pointer);}catch{return false;}}
    contacts.set(key,{b,pointer});b.dataset.held='';
    b.focus({preventScroll:true});reconcile();return true;
  }
  function lift(key,cause){
    if(!contacts.has(key))return;
    drop(key);reconcile(cause);
  }
  grid.addEventListener('pointerdown',e=>{
    const b=button(e);if(!b||e.button!==0)return;
    if(start(b,'p:'+e.pointerId,e.pointerId))e.preventDefault();
  });
  function pointerEnd(e){
    const key='p:'+e.pointerId;if(!contacts.has(key))return;
    if(e.type==='pointerup')lift(key,'pointer_up');
    else end(null,e.type==='pointercancel'?'pointer_cancel':'lost_capture');
  }
  window.addEventListener('pointerup',pointerEnd,true);
  window.addEventListener('pointercancel',pointerEnd,true);
  grid.addEventListener('lostpointercapture',pointerEnd);
  grid.addEventListener('pointermove',e=>{
    const c=contacts.get('p:'+e.pointerId);if(!c)return;
    if(!(e.buttons&1)){end(null,'contact_lost');return;}
    const r=c.b.getBoundingClientRect();
    const pad=e.pointerType==='touch'?Math.min(6,Math.max(0,(Math.min(e.width,e.height)-1)/2)):0;
    const other=e.pointerType==='touch'&&document.elementFromPoint(e.clientX,e.clientY)?.closest('button');
    if((other&&other!==c.b)||e.clientX<r.left-pad||e.clientX>r.right+pad||
       e.clientY<r.top-pad||e.clientY>r.bottom+pad)end(null,'left_key');
  });
  grid.addEventListener('contextmenu',e=>{if(button(e))e.preventDefault();});
  grid.addEventListener('keydown',e=>{
    const from=button(e);if(!from||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
    const b=arrowsEnabled&&arrows[e.key]?grid.querySelector('[data-cue="'+arrows[e.key]+'"]'):
      (e.key===' '||e.key==='Enter'?from:null);
    if(!b)return;
    e.preventDefault();if(!e.repeat)start(b,'k:'+(e.code||e.key));
  });
  window.addEventListener('keyup',e=>{
    const key='k:'+(e.code||e.key);
    if(contacts.has(key)){e.preventDefault();lift(key,'key_up');}
  },true);
  grid.addEventListener('focusout',e=>{if(!grid.contains(e.relatedTarget)||(!arrowsEnabled&&e.target===held?.b))end(null,'focus_lost');});
  window.addEventListener('blur',()=>end(null,'focus_lost'));
  window.addEventListener('pagehide',()=>end(null,'page_hidden'));
  window.addEventListener('exhibit:before-navigate',()=>end(null,'page_hidden'));
  document.addEventListener('visibilitychange',()=>{if(document.hidden)end(null,'page_hidden');});
  return {end,conflicts:cue=>[...contacts.values()].some(c=>c.b.dataset.cue===opposite[cue])};
}
