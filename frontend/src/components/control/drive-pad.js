// One physical press owns one neural request. Releasing never submits a replacement cue.
export function bindDrivePad(grid,{canPress,press,renew,release,renewMs,buttonFor,arrowsEnabled=true,onEnd}) {
  if(!grid)return null;
  const arrows={ArrowUp:'forward',ArrowDown:'backward',ArrowLeft:'left',ArrowRight:'right'};
  let held=null;
  const uuid=()=>crypto.randomUUID().replaceAll('-','');
  const button=buttonFor??(e=>e.target.closest?.('#baseActions button[data-cue]'));
  function sendRelease(h){release(h).catch(()=>{});} // Lease expiry covers a lost final packet.
  function end(id,cause='system_end'){
    const h=held;if(!h || (id && id!==h.id))return;
    held=null;h.cause=cause;clearTimeout(h.timer);delete h.b.dataset.held;
    if(h.pointer!=null && h.b.hasPointerCapture(h.pointer))h.b.releasePointerCapture(h.pointer);
    sendRelease(h);onEnd?.(h);
  }
  async function pulse(h){
    if(held!==h)return;
    const start=performance.now();
    try{
      if(!(await renew(h,++h.seq)).live){end(h.id,'renew_denied');return;}
      if(held===h)h.timer=setTimeout(()=>pulse(h),Math.max(0,renewMs-(performance.now()-start)));
    }catch{end(h.id,'renew_failed');}
  }
  function start(b,input){
    if(!canPress(b))return false;
    if(held){
      // A deliberate new arrow is the latest stick direction; releasing the old key
      // afterwards must not release this one. Never synthesize a press on touch drift.
      if(!arrowsEnabled||!held.key||!input.key||held.b===b)return false;
      end(held.id,'direction_change');
    }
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
    }).catch(()=>end(h.id,'press_failed'));
    return true;
  }
  grid.addEventListener('pointerdown',e=>{
    const b=button(e);if(!b||!e.isPrimary||e.button!==0)return;
    if(start(b,{pointer:e.pointerId}))e.preventDefault();
  });
  function pointerEnd(e){if(held?.pointer===e.pointerId)end(held.id,
    e.type==='pointerup'?'pointer_up':e.type==='pointercancel'?'pointer_cancel':'lost_capture');}
  window.addEventListener('pointerup',pointerEnd,true);
  window.addEventListener('pointercancel',pointerEnd,true);
  grid.addEventListener('lostpointercapture',pointerEnd);
  grid.addEventListener('pointermove',e=>{
    if(held?.pointer!==e.pointerId)return;
    const r=held.b.getBoundingClientRect();
    if(!(e.buttons&1)){end(held.id,'contact_lost');return;}
    // A finger covers an area. Allow at most 6px of edge jitter, and never
    // extend a grip onto another button, even if the two keys are adjacent.
    const pad=e.pointerType==='touch'?Math.min(6,Math.max(0,(Math.min(e.width,e.height)-1)/2)):0;
    const other=e.pointerType==='touch'&&document.elementFromPoint(e.clientX,e.clientY)?.closest('button');
    if((other&&other!==held.b)||e.clientX<r.left-pad||e.clientX>r.right+pad||
       e.clientY<r.top-pad||e.clientY>r.bottom+pad)end(held.id,'left_key');
  });
  grid.addEventListener('contextmenu',e=>{if(button(e))e.preventDefault();});
  grid.addEventListener('keydown',e=>{
    const from=button(e);if(!from || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey)return;
    const b=arrowsEnabled&&arrows[e.key]?grid.querySelector('[data-cue="'+arrows[e.key]+'"]'):
      (e.key===' '||e.key==='Enter'?from:null);
    if(!b)return;
    e.preventDefault();
    if(!e.repeat)start(b,{key:e.code||e.key});
  });
  window.addEventListener('keyup',e=>{
    if(held?.key===(e.code||e.key)){e.preventDefault();end(held.id,'key_up');}
  },true);
  grid.addEventListener('focusout',e=>{if(held?.b===e.target)end(held.id,'focus_lost');});
  window.addEventListener('blur',()=>end(null,'focus_lost'));
  window.addEventListener('pagehide',()=>end(null,'page_hidden'));
  document.addEventListener('visibilitychange',()=>{if(document.hidden)end(null,'page_hidden');});
  return {end};
}
