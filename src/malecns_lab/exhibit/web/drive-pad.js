// One physical press owns one neural request. Releasing never submits a replacement cue.
export function bindDrivePad(grid,{canPress,press,renew,release,renewMs}) {
  if(!grid)return null;
  const arrows={ArrowUp:'forward',ArrowDown:'backward',ArrowLeft:'left',ArrowRight:'right'};
  let held=null;
  const uuid=()=>crypto.randomUUID().replaceAll('-','');
  const button=e=>e.target.closest?.('#baseActions button[data-cue]');
  function sendRelease(h){release(h).catch(()=>{});} // Lease expiry covers a lost final packet.
  function end(id){
    const h=held;if(!h || (id && id!==h.id))return;
    held=null;clearTimeout(h.timer);delete h.b.dataset.held;
    if(h.pointer!=null && h.b.hasPointerCapture(h.pointer))h.b.releasePointerCapture(h.pointer);
    sendRelease(h);
  }
  async function pulse(h){
    if(held!==h)return;
    try{
      if(!(await renew(h,++h.seq)).live){end(h.id);return;}
      if(held===h)h.timer=setTimeout(()=>pulse(h),renewMs);
    }catch{end(h.id);}
  }
  function start(b,input){
    if(held||!canPress(b))return false;
    const h={b,id:uuid(),grip:uuid(),cue:b.dataset.cue,seq:0,timer:0,...input};
    b.focus({preventScroll:true});
    if(h.pointer!=null){
      try{b.setPointerCapture(h.pointer);}catch{return false;}
    }
    held=h;b.dataset.held='';
    press(h).then(()=>{
      // Release can reach the server before press. Don't send any permit after key-up.
      if(held!==h){sendRelease(h);return;}
      pulse(h);
    }).catch(()=>end(h.id));
    return true;
  }
  grid.addEventListener('pointerdown',e=>{
    const b=button(e);if(!b||!e.isPrimary||e.button!==0)return;
    if(start(b,{pointer:e.pointerId}))e.preventDefault();
  });
  function pointerEnd(e){if(held?.pointer===e.pointerId)end();}
  window.addEventListener('pointerup',pointerEnd,true);
  window.addEventListener('pointercancel',pointerEnd,true);
  grid.addEventListener('lostpointercapture',pointerEnd);
  grid.addEventListener('pointermove',e=>{
    if(held?.pointer!==e.pointerId)return;
    const r=held.b.getBoundingClientRect();
    if(!(e.buttons&1)||e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)end();
  });
  grid.addEventListener('contextmenu',e=>{if(button(e))e.preventDefault();});
  grid.addEventListener('keydown',e=>{
    const from=button(e);if(!from || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey)return;
    const b=arrows[e.key]?grid.querySelector('[data-cue="'+arrows[e.key]+'"]'):
      (e.key===' '||e.key==='Enter'?from:null);
    if(!b)return;
    e.preventDefault();
    if(!e.repeat)start(b,{key:e.code||e.key});
  });
  window.addEventListener('keyup',e=>{
    if(held?.key===(e.code||e.key)){e.preventDefault();end();}
  },true);
  grid.addEventListener('focusout',e=>{if(held?.b===e.target)end();});
  window.addEventListener('blur',()=>end());
  window.addEventListener('pagehide',()=>end());
  document.addEventListener('visibilitychange',()=>{if(document.hidden)end();});
  return {end};
}
