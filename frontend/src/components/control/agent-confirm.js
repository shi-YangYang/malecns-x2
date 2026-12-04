// Voice and text share this one-use touch-display ticket. Expiry never starts an action.
import {registerFaceLabels} from '../../shared/locale-copy.js';

const $=id=>document.getElementById(id);
export function bindConfirmation({post,onError}){
  const box=$('agentSuggestion');if(!box)return null;
  const title=$('suggestionTitle'),note=$('suggestionNote'),yes=$('acceptSuggestion'),no=$('skipSuggestion');
  const seconds=$('approvalSeconds'),meter=$('approvalMeter');
  let shown=null,ignored=null,deadline=0,timer=0,pressed=null;
  const left=()=>shown?Math.min(deadline-performance.now(),shown.expires*1000-Date.now()):0;
  let lastState=null,lastAvailable=false;
  function close(ignore=true){
    if(shown && ignore)ignored=shown.id;
    clearInterval(timer);shown=null;pressed=null;
    if(box.open)box.close();
  }
  function cancel(){
    const id=shown?.id;close();
    if(id)post('agent/dismiss',{id},true).catch(()=>{});
  }
  function tick(){
    const n=Math.max(0,Math.ceil(left()/1000));
    if(!n){cancel();return;}
    if(seconds.textContent!==String(n))seconds.textContent=String(n);
    meter.value=n;
  }
  function sync(state,available){
    lastState=state;lastAvailable=available;
    if(document.hidden){close(false);return;}
    const item=state.suggestion, data=[...(state.catalog||[]),...(state.faces||[])].find(x=>x.key===item?.cue);
    if(!available||!data){if(shown)cancel();return;}
    if(item.id===ignored||item.id===shown?.id)return;
    close();
    if(!(item.expires*1000>Date.now())){ignored=item.id;return;}
    shown={...item,session:state.session}; deadline=performance.now()+Math.min(60000,item.expires*1000-Date.now());
    if(data.label_en)registerFaceLabels([data]);
    title.textContent='让 X2「'+data.label+'」？';
    note.textContent=['left','right'].includes(item.cue)?'原地转约 90°。':
        ['forward','backward'].includes(item.cue)?'短走 2 秒，实际距离因步态而异。':'点「执行」开始；不选择就不会执行。';
    yes.disabled=false;yes.textContent='执行';box.showModal();no.focus({preventScroll:true});
    tick();if(shown)timer=setInterval(tick,150);
  }
  yes.addEventListener('pointerdown',()=>{pressed=shown?.id;});
  yes.addEventListener('keydown',e=>{if(!e.repeat&&(e.key==='Enter'||e.key===' '))pressed=shown?.id;});
  yes.addEventListener('click',()=>{
    if(!shown||pressed!==shown.id||left()<=0||yes.disabled)return;
    const {id,session}=shown;yes.disabled=true;close();
    post('agent/accept',{id,session}).catch(onError);
  });
  no.onclick=cancel;
  box.addEventListener('cancel',e=>{e.preventDefault();cancel();});
  box.addEventListener('close',()=>{if(!box.open&&shown)cancel();});
  // A hidden tab isn't an operator pressing Cancel on the touch display.
  document.addEventListener('visibilitychange',()=>{if(document.hidden)close(false);else if(lastState)sync(lastState,lastAvailable);});
  window.addEventListener('pagehide',()=>close(false));
  return {sync};
}
