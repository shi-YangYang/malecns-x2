// Real movement is confirmed only here, on the control screen. A timer can only dismiss.
import {bindDrivePad} from './drive-pad.js';
const $=id=>document.getElementById(id);
export function bindConfirmation({post,gesture,direction,renew,release,renewMs}){
  const box=$('agentSuggestion');if(!box)return null;
  const title=$('suggestionTitle'),note=$('suggestionNote'),yes=$('acceptSuggestion'),no=$('skipSuggestion');
  const seconds=$('approvalSeconds'),meter=$('approvalMeter');
  const dirs=new Set(['forward','backward','left','right']);
  let shown=null,ignored=null,deadline=0,timer=0,pressed=null,holding=null,ready=false;
  function left(){return shown?Math.min(deadline-performance.now(),shown.expires*1000-Date.now()):0;}
  function close(){
    if(shown)ignored=shown.id;
    clearInterval(timer);timer=0;shown=null;pressed=null;
    if(box.open)box.close();
  }
  function cancel(){
    const id=shown?.id;
    if(holding)pad.end();
    close();
    if(id)post('agent/dismiss',{id},true).catch(()=>{});
  }
  function tick(){
    if(!shown||holding)return;
    const n=Math.max(0,Math.ceil(left()/1000));
    if(!n){cancel();return;}
    if(seconds.textContent!==String(n))seconds.textContent=String(n);
    meter.value=n;
  }
  const pad=bindDrivePad(box,{buttonFor:e=>e.target.closest?.('#acceptSuggestion')===yes&&dirs.has(shown?.cue)?yes:null,
    arrowsEnabled:false,canPress:()=>ready&&!!shown&&!holding&&left()>0&&!yes.disabled,renew,release,renewMs,
    press:h=>{
      const item=shown;holding=h.id;pressed=null;clearInterval(timer);
      box.dataset.holding='';note.textContent='松开就收步。';
      return direction(item,h);
    },onEnd:()=>{holding=null;close();}});
  function sync(state,available,linkReady){
    ready=available;
    if(holding){
      if(!linkReady||state.halted||state.session!==shown?.session)pad.end();
      return;
    }
    const item=state.suggestion,data=state.catalog?.find(x=>x.key===item?.cue);
    if(!available||state.mode!=='real'||!data||document.hidden){
      if(shown)cancel();
      return;
    }
    if(item.id===ignored)return;
    if(shown?.id===item.id)return;
    close();
    if(!(item.expires*1000>Date.now())){ignored=item.id;return;}
    shown={...item,session:state.session};deadline=performance.now()+Math.min(60000,item.expires*1000-Date.now());
    delete box.dataset.holding;yes.dataset.cue=item.cue;yes.disabled=false;
    title.textContent='让 X2「'+data.label+'」？';
    note.textContent=dirs.has(item.cue)?'按住执行，松开就停。倒计时结束不会启动。':'点「执行」开始动作；不选择就不会执行。';
    yes.textContent=dirs.has(item.cue)?'按住执行':'执行';box.showModal();no.focus({preventScroll:true});
    tick();if(shown)timer=setInterval(tick,150);
  }
  yes.addEventListener('pointerdown',()=>{pressed=shown?.id;});
  yes.addEventListener('keydown',e=>{if(!e.repeat&&(e.key==='Enter'||e.key===' '))pressed=shown?.id;});
  yes.addEventListener('click',()=>{
    if(!ready||!shown||dirs.has(shown.cue)||pressed!==shown.id||left()<=0||yes.disabled)return;
    const item=shown;yes.disabled=true;close();
    gesture(item).catch(()=>{});
  });
  no.onclick=cancel;
  box.addEventListener('cancel',e=>{e.preventDefault();cancel();});
  box.addEventListener('close',()=>{if(!box.open&&shown)cancel();});
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&shown)cancel();});
  window.addEventListener('pagehide',()=>{if(shown)cancel();});
  return {sync,end:pad.end};
}
