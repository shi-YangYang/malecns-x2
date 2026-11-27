const $=id=>document.getElementById(id);
const NS='http://www.w3.org/2000/svg';
// A single, offline set of line symbols for the two Pico screens. Labels carry the meaning.
const drawings={
  fly:'M10 7c-2-5-8-5-7 0 1 3 5 5 8 6m3-6c2-5 8-5 7 0-1 3-5 5-8 6M9 11c-4 1-6 4-5 6 2 2 5 0 7-3m4-3c4 1 6 4 5 6-2 2-5 0-7-3M10 8a2 2 0 1 1 4 0c0 1-1 2-2 2s-2-1-2-2zm2 2c-3 1-2 8 0 10 2-2 3-9 0-10zm-1-5L9 3m4 2 2-2',
  power:'M12 3v9m-5-7a8.5 8.5 0 1 0 10 0',
  chevron:'m6 9 6 6 6-6', check:'m5 12 4 4L19 6',
  forward:'M12 20V4m-7 7 7-7 7 7',
  left:'M19 20v-6a6 6 0 0 0-6-6H4m5-5L4 8l5 5',
  right:'M5 20v-6a6 6 0 0 1 6-6h9m-5-5 5 5-5 5',
  idle:'M7 5h3v14H7zm7 0h3v14h-3z', stop:'M6 6h12v12H6z',
  play:'m8 4 12 8-12 8z', pulse:'M2 12h5l3-7 4 15 3-8h5',
  rotate:'M20 8c-2-2-5-3-8-3C6 5 2 8 2 12s4 7 10 7 10-3 10-7m-2-8v4h-4',
  robot:'M5 8a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM9 10v2m6-2v2m-5 4h4M2 10v4m20-4v4M12 2v3',
  wave:'M6 14 4 9q-1-3 1-3l3 5-2-7q0-2 2-1l3 7-1-7q1-2 2-1l2 8V5q1-2 2 0l1 8 2-3q2-2 2 1l-2 6q-3 6-9 3l-4-4z',
  heart:'M12 21 3.9 13C-2 6 7 0 12 7c5-7 14-1 8.1 6z',
  spark:'m12 2 2.6 7.4L22 12l-7.4 2.6L12 22l-2.6-7.4L2 12l7.4-2.6z',
  handshake:'m2 13 4-8 4 2 3-2 4 1 5 7-3 4-2 1-2 2-3-1-6-5-2 1zm5-1 6 5m-3-3 5 4m1-11-3-1-4 4q0 2 2 1l2-1 6 6',
  clap:'m3 13 4-6q1-1 2 1l-2 5 4-7q2-1 2 1l-4 8 5-5q2 0 1 2l-5 7q-4 4-7-1zm10 7q3 1 5-3l3-6q0-2-2-1l-2 3m1-8 2-2m-6 1V2m6 5h2',
  salute:'M3 17q0-5 4-8l4-4 7-1q2 1 0 2l-6 2-2 3 5-1q2 1 0 2l-6 2-2 5z',
  bow:'M16 5a2 2 0 1 1-4 0 2 2 0 0 1 4 0zm-1 4-5 4 5 5m-5-5-4 7m7-9 6 1m-4-3 6 1',
  smile:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0zM8.5 9.5h.1m6.8 0h.1M8 14q4 5 8 0'
};
const sprite=document.createElementNS(NS,'svg');sprite.classList.add('symbols');sprite.setAttribute('aria-hidden','true');
for(const [name,path] of Object.entries(drawings)){
  const sym=document.createElementNS(NS,'symbol'), p=document.createElementNS(NS,'path');
  sym.id='fx-'+name;sym.setAttribute('viewBox','0 0 24 24');p.setAttribute('d',path);sym.append(p);sprite.append(sym);
}
document.body.prepend(sprite);
function icon(key){
  const svg=document.createElementNS(NS,'svg'),use=document.createElementNS(NS,'use');
  svg.setAttribute('class','icon');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
  use.setAttribute('href','#fx-'+key);svg.append(use);return svg;
}

const label={}, kind={};
const featured=['wave','preset_1007_3','preset_3017_11','preset_1003_2','preset_1013_2','preset_3001_11'];
const signs={1001:'wave',1002:'wave',1003:'handshake',1004:'heart',1007:'heart',1008:'wave',
             1010:'spark',1011:'wave',1013:'salute',3001:'bow',3008:'heart',3017:'clap',3031:'wave'};
function mountPresetPicker(groups,filter){
  const trigger=$('presetGroup'),list=$('presetOptions'),root=trigger.parentElement;
  const entries=[['featured','精选动作'],...groups.map(g=>[g,g])];
  let selected=0;
  const options=entries.map(([,name],i)=>{
    const b=document.createElement('button');b.type='button';b.className='picker-option';b.tabIndex=-1;
    b.setAttribute('role','option');b.setAttribute('aria-selected',String(i===selected));
    b.append(document.createTextNode(name),icon('check'));return b;
  });
  list.replaceChildren(...options);trigger.disabled=!groups.length;filter(entries[selected][0]);
  function place(){
    if(list.hidden)return;
    const r=trigger.getBoundingClientRect(),pad=root.closest('.pad').getBoundingClientRect();
    const below=Math.min(innerHeight,pad.bottom)-r.bottom-12,above=r.top-Math.max(0,pad.top)-12;
    const up=below<list.scrollHeight+2&&above>below;
    root.classList.toggle('opens-up',up);list.style.maxHeight=Math.max(0,up?above:below)+'px';
  }
  function open(){
    list.hidden=false;trigger.setAttribute('aria-expanded','true');place();options[selected].focus({preventScroll:true});
    options[selected].scrollIntoView({block:'nearest'});
  }
  function close(restore=false){
    if(list.hidden)return;
    trigger.setAttribute('aria-expanded','false');list.hidden=true;
    if(restore)trigger.focus({preventScroll:true});
  }
  trigger.addEventListener('click',()=>list.hidden?open():close(true));
  trigger.addEventListener('keydown',e=>{
    if(['ArrowDown','ArrowUp'].includes(e.key)){e.preventDefault();open();}
  });
  list.addEventListener('keydown',e=>{
    const i=options.indexOf(document.activeElement),n=options.length;
    if(e.key==='Escape'){e.preventDefault();close(true);return;}
    if(e.key==='Tab'){close(true);return;} // Continue normal Tab navigation from the trigger.
    if(e.key==='Enter'||e.key===' '){e.preventDefault();choose(i);return;}
    const next={ArrowDown:(i+1)%n,ArrowUp:(i+n-1)%n,Home:0,End:n-1}[e.key];
    if(next!==undefined){e.preventDefault();options[next].focus();}
  });
  function choose(i){
    if(i<0)return;
    options[selected].setAttribute('aria-selected','false');selected=i;
    options[i].setAttribute('aria-selected','true');
    const [key,name]=entries[i];text('groupName',name);trigger.setAttribute('aria-label','选择动作分类：'+name);
    filter(key);close(true);
  }
  list.addEventListener('click',e=>choose(options.indexOf(e.target.closest('[role="option"]'))));
  document.addEventListener('pointerdown',e=>{if(!root.contains(e.target))close();});
  root.addEventListener('focusout',e=>{if(!root.contains(e.relatedTarget))close();});
  window.addEventListener('resize',place);
}
let menuInstance=null;
// Arrow keys explore the controls; only native button activation sends a cue.
function bindPadNavigation(grid,compass){
  if(!grid)return;
  grid.setAttribute('role','group');
  grid.setAttribute('aria-description','方向键选择，回车或空格执行。');
  grid.addEventListener('keydown',e=>{
    const directions={ArrowUp:'forward',ArrowDown:'idle',ArrowLeft:'left',ArrowRight:'right'};
    const from=e.target.closest?.('button[data-cue]'),dir=directions[e.key];
    if(!dir||!from||from.disabled||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
    e.preventDefault();
    if(from.getAttribute('aria-disabled')==='true')return;
    const keys=[...grid.querySelectorAll('button[data-cue]:not([hidden]):enabled:not([aria-disabled="true"])')];
    let next;
    if(compass)next=keys.find(b=>b.dataset.cue===dir);
    else{
      // Use actual key positions, including the scroll offset and responsive column count.
      const h=dir==='left'||dir==='right',sign=dir==='forward'||dir==='left'?-1:1;
      const r=from.getBoundingClientRect(),cx=r.left+r.width/2,cy=r.top+r.height/2;
      let nearest=Infinity;
      for(const b of keys){
        if(b===from)continue;
        const t=b.getBoundingClientRect(),dx=t.left+t.width/2-cx,dy=t.top+t.height/2-cy;
        const along=sign*(h?dx:dy),across=Math.abs(h?dy:dx);
        if(along>1&&across<(h?r.height+t.height:r.width+t.width)/2-1&&along<nearest){
          nearest=along;next=b;
        }
      }
    }
    next?.focus();
  });
}
bindPadNavigation($('baseActions'),true);bindPadNavigation($('presetActions'),false);
function buildMenu(){
  if(menuInstance===state.instance)return;
  const entries=state.catalog||[], groups=[...new Set(entries.map(a=>a.group).filter(g=>g!=='基础动作'))];
  for(const a of entries){label[a.key]=a.label;kind[a.key]=a.group;}
  if($('baseActions')){
    const grid=$('presetActions');
    function button(a,base){
      const b=document.createElement('button');b.type='button';b.id=a.key;b.dataset.cue=a.key;
      b.disabled=true;b.className='arcade-key '+(base?'base-choice':'preset-choice');
      const glyph=base?a.key:a.key==='wave'?'wave':signs[a.key.split('_')[1]]||'smile';
      const caption=document.createElement('span');caption.textContent=a.label;
      const face=document.createElement('span');face.className='key-face';face.append(icon(glyph),caption);b.append(face);return b;
    }
    $('baseActions').replaceChildren(...entries.filter(a=>a.group==='基础动作').map(a=>button(a,true)));
    const presets=entries.filter(a=>a.group!=='基础动作'), buttons=new Map(presets.map(a=>[a.key,button(a,false)]));
    mountPresetPicker(groups,group=>{
      const all=group==='featured'
        ? [...featured,...presets.map(p=>p.key).filter(k=>!featured.includes(k))]
        : presets.map(p=>p.key);
      for(const k of all){const b=buttons.get(k);if(!b)continue;
        b.hidden=group==='featured'?!featured.includes(k):kind[k]!==group;
        grid.append(b);
      }
      grid.scrollTop=0;
    });
  }
  menuInstance=state.instance;
}
const phaseText={stimulus:'正在接收',decoded:'收到信号',sent:'准备动作',measured:'动起来了',
  stopping:'正在停止',completed:'动作完成',stopped:'已停稳',cancelled:'已取消',held:'这次没动',failed:'未确认完成'};
let state,token,connected=false,submission=null,atlas=null,source=null,cameraBusy=false,cameraOK=false;
const interruptible=new Set(['stimulus','decoded','sent','measured']);
const inFlight=new Set([...interruptible,'stopping']),sendingControls=new Set();
let stoppingId=null;
let seenRequest=null;
function text(id,value){const el=$(id);if(el&&el.textContent!==value)el.textContent=value;}
function show(id,yes){const e=$(id);if(e)e.hidden=!yes;}
function busy(){return inFlight.has(state?.current?.phase);}
// Temporary interlocks keep the keycap and keyboard focus in place. An offline key is natively disabled.
function setKeyLock(b,unavailable,locked){
  if(b.disabled!==unavailable)b.disabled=unavailable;
  const temporary=!unavailable&&locked;
  if(temporary===b.hasAttribute('aria-disabled'))return;
  if(temporary){
    b.setAttribute('aria-disabled','true');
    if(b!==document.activeElement)b.tabIndex=-1;
  }else{b.removeAttribute('aria-disabled');b.removeAttribute('tabindex');}
}
// A turn starts on the server's accepted stimulus. Its narration arrives in
// pieces on the existing SSE stream, not as one bubble per simulator event.
const chat=$('chat'), turns=new Map(), reducedTyping=matchMedia('(prefers-reduced-motion: reduce)');
let typingTimer=0;
function atChatEnd(){return chat.scrollHeight-chat.clientHeight-chat.scrollTop<24;}
function chatEntry(role,who){
  const row=document.createElement('div'),name=document.createElement('span'),body=document.createElement('p');
  row.className='chat-entry';row.dataset.role=role;name.className='chat-by';name.textContent=who;
  body.className='chat-message';row.append(name,body);return {row,body};
}
function beginTurn(id,cue){
  if(!chat||!id||turns.has(id))return;
  const follow=atChatEnd(),group=document.createElement('div');
  group.className='chat-turn';group.dataset.requestId=id;
  const user=chatEntry('user','你'),fly=chatEntry('assistant','果蝇');
  const action=label[cue]??state.catalog?.find(a=>a.key===cue)?.label;
  user.body.textContent=action?'发出指令【'+action+'】':'发出动作指令';
  const ink=document.createElement('span'),visible=document.createTextNode(''),spoken=document.createElement('span');
  ink.className='chat-ink';ink.setAttribute('aria-hidden','true');ink.append(visible);
  spoken.className='chat-verbatim';fly.body.append(ink,spoken);group.append(user.row,fly.row);
  turns.set(id,{group,ink,visible,spoken,seen:new Set(),pending:[]});
  chat.querySelector('.chat-empty')?.remove();chat.append(group);
  if(turns.size>8){const [first,oldest]=turns.entries().next().value;oldest.group.remove();turns.delete(first);}
  if(follow)chat.scrollTop=chat.scrollHeight;
}
function paintChat(){
  typingTimer=0;
  const follow=atChatEnd(),instant=reducedTyping.matches||document.hidden;
  let more=false;
  for(const turn of turns.values()){
    const q=turn.pending;if(!q.length)continue;
    // Drain bursts faster without delaying incoming data or the control page.
    const n=instant?q.length:Math.ceil(q.length/18);
    turn.visible.appendData(q.splice(0,n).join(''));
    turn.ink.classList.toggle('is-streaming',q.length>0);if(q.length)more=true;
  }
  if(follow)chat.scrollTop=chat.scrollHeight;
  if(more)typingTimer=setTimeout(paintChat,30);
}
function appendNarration(id,part,fromSnapshot=false){
  const turn=turns.get(id);if(!turn||!part.text)return;
  const key=part.time+':'+part.text;if(turn.seen.has(key))return;
  turn.seen.add(key);
  // Announce each received phrase once, not once per painted character.
  turn.spoken.append(document.createTextNode(part.text));turn.pending.push(...part.text);
  if(fromSnapshot){
    const follow=atChatEnd();turn.visible.appendData(turn.pending.splice(0).join(''));
    turn.ink.classList.remove('is-streaming');if(follow)chat.scrollTop=chat.scrollHeight;
  }else if(!typingTimer)paintChat();
}
// The service keeps the last result for its journal. A fresh visitor only joins
// a live round; a spectator who saw that round can keep reading its outcome.
function adoptSnapshot(s){
  const oldId=state?.current?.id, cur=s.current;
  if(submission&&(cur?.id===submission.id||(submission.accepted&&s.seq>submission.from)))submission=null;
  if(cur && inFlight.has(cur.phase))seenRequest=cur.id;
  if(!cur || cur.id!==seenRequest){s.current=null;seenRequest=null;}
  state=s;
  if(s.current)beginTurn(s.current.id,s.current.cue);
  for(const part of s.messages||[])appendNarration(part.request_id,part,true);
  if(oldId!==s.current?.id)atlas?.clear();
  if(busy() && cur.frames?.length)atlas?.setFrame(cur.frames.at(-1));
}
function render(){
  if(!state)return;
  buildMenu();
  const cur=state.current, ready=state.sim==='ready'&&state.brain==='ready', pending=busy();
  const active=connected&&!state.halted&&interruptible.has(cur?.phase);
  if(!pending||state.halted||stoppingId!==cur?.id)stoppingId=null;
  const unavailable=!connected||!ready||state.halted, locked=!!submission||pending;
  const cue=active?cur.cue:!unavailable?submission?.cue:null;
  text('readiness',cur?.phase==='stopping'?'正在停止…':state.halted?'互动已暂停':cue?'本轮动作：'+label[cue]:!unavailable?'选个动作':'');
  for(const b of document.querySelectorAll('[data-cue]')){
    setKeyLock(b,unavailable,locked);
    b.classList.toggle('chosen',active&&cur.cue===b.dataset.cue);
  }
  if($('stop'))$('stop').disabled=!active||stoppingId===cur?.id;
  for(const id of ['start','resume'])if($(id))setKeyLock($(id),!connected,sendingControls.has(id));
  show('resume',state.halted&&!pending&&ready);
  show('start',state.brain==='ready'&&['error','off'].includes(state.sim)&&!pending);
  text('decoded',cur?.decoded?label[cur.decoded]||'—':cur?.phase==='held'?'没听清':'—');
  text('feedback',!connected?'正在连接':state.brain==='error'||state.sim==='error'?'暂时离线':!cur?(state.halted?'互动已暂停':'等待互动'):cur.cue==='idle'&&cur.phase==='sent'?'正在站稳':phaseText[cur.phase]||'等待回应');
  document.body.dataset.requestId=cur?.id??'';document.body.dataset.phase=cur?.phase??'idle';
  if($('atlas'))document.body.toggleAttribute('data-atlas-idle',connected&&state.brain==='ready'&&!pending);
  if(!connected||!ready){show('camera',false);show('cameraOff',true);cameraOK=false;}
  text('cameraNote',!connected?'正在连接机器人':state.sim==='off'?'点「开始体验」唤醒机器人':state.sim==='error'?'重新开始体验':ready?'正在接收画面':'机器人正在准备');
}
function apply(ev){
  if(ev.kind==='snapshot'){if(ev.data.instance!==state.instance){location.reload();return;}adoptSnapshot(ev.data);render();return;}
  if(ev.instance!==state.instance){location.reload();return;}
  if(ev.seq<=state.seq)return;
  state.seq=ev.seq;const d=ev.data, rid=ev.request_id;
  if(ev.kind==='system') Object.assign(state,d);
  else if(ev.kind==='stimulus'){
    if(rid===submission?.id)submission=null;
    seenRequest=rid;
    state.current={id:rid,cue:d.cue,phase:'stimulus',frames:[],decoded:null,feedback:null};
    beginTurn(rid,d.cue);
    atlas?.clear();text('actionError','');
  }else if(ev.kind==='stop'){
    state.halted=true;if(rid && state.current?.id===rid) state.current.phase='stopping';
  }else if(ev.kind==='message'){
    appendNarration(rid,d);
  }else if(rid && state.current?.id===rid){
    const c=state.current;
    if(ev.kind==='activity'){c.frames.push(d);atlas?.setFrame(d);}
    if(ev.kind==='decoded'){c.decoded=d.decoded;c.phase='decoded';}
    if(ev.kind==='dispatched') c.phase='sent';
    if(ev.kind==='feedback'){c.feedback=d;c.phase=d.phase;}
    if(ev.kind==='terminal'){c.phase=d.phase;c.result=d;if(d.phase==='failed')text('actionError','这次没能确认动作完成，请稍后再试。');}
  }
  render();
}
async function post(route,payload={}){
  const response=await fetch('/api/'+route,{method:'POST',headers:{'Content-Type':'application/json','X-Exhibit-Token':token},body:JSON.stringify(payload)});
  const data=await response.json();
  if(!response.ok)throw new Error(response.status===409?'请等当前动作结束，或先恢复互动。':'操作未送达，请稍后再试。');
  return data;
}
document.addEventListener('click',async e=>{
  const b=e.target.closest?.('[data-cue]');
  if(!b||b.disabled||b.hidden||b.hasAttribute('aria-disabled')||submission||busy()||!connected)return;
  const req={id:crypto.randomUUID().replaceAll('-',''),cue:b.dataset.cue,from:state.seq,accepted:false};
  submission=req;text('actionError','');render();
  // HTTP and SSE can arrive in either order. A 202 alone must not unlock the pad.
  try{await post('cue',{id:req.id,cue:req.cue});req.accepted=true;}
  catch(e){if(submission===req){submission=null;text('actionError',e.message);render();}}
});
for(const id of ['stop','resume','start']) if($(id)) $(id).addEventListener('click',async()=>{
  if($(id).disabled||$(id).hidden||$(id).hasAttribute('aria-disabled'))return;
  const rid=state.current?.id;
  if(id==='stop')stoppingId=rid;else sendingControls.add(id);
  render();text('actionError','');
  try{await post(id);}
  catch(e){if(id==='stop'&&stoppingId===rid)stoppingId=null;text('actionError',e.message);}
  finally{sendingControls.delete(id);render();}
});
async function camera(){
  if(!$('camera')||(document.hidden && cameraOK)||cameraBusy) return;
  if(!connected||state?.sim!=='ready'){show('camera',false);show('cameraOff',true);return;}
  cameraBusy=true;
  try{
    const url='/api/frame.png?t='+Date.now();
    const im=$('camera');
    await new Promise((resolve,reject)=>{im.onload=resolve;im.onerror=reject;im.src=url;});
    cameraOK=true;
  }catch{cameraOK=false;}
  finally{cameraOK=cameraOK&&connected&&state?.sim==='ready';show('camera',cameraOK);show('cameraOff',!cameraOK);cameraBusy=false;}
}
async function main(){
  const r=await fetch('/api/state');if(!r.ok)throw new Error('控制服务未连接');
  const s=await r.json();token=s.token;delete s.token;adoptSnapshot(s);render();
  source=new EventSource('/api/events?since='+state.seq);
  source.onopen=()=>{connected=true;render();camera();};
  source.onerror=()=>{connected=false;render();};
  source.onmessage=e=>apply(JSON.parse(e.data));
  if($('atlas')){
    try{
      const {createAtlas}=await import('./atlas.js');
      atlas=await createAtlas($('atlas'));
      const latest=state.current?.frames?.at(-1);
      if(busy() && latest)atlas.setFrame(latest);
    }catch(e){text('atlasError',e.message);}
  }
  if($('camera')) {setInterval(camera,380);document.addEventListener('visibilitychange',camera);}
}
// Attribution is available by direct link; the exhibit itself has no navigation bar.
const about=$('credits');
function syncCredits(){
  if(location.hash!=='#credits'){if(about.open)about.close();return;}
  if(about.open)return;
  if(!$('creditText').hasChildNodes())$('creditText').innerHTML=
    '<p>中枢总览使用 MaleCNS 官方主要解剖分区的轮廓。区域内的神经元根据 <a href="https://male-cns.janelia.org/download/" target="_blank" rel="noopener">MaleCNS v1.0</a> 的神经元位置、连接和对应编号的三维骨架绘制。展台简化并着色了轮廓和骨架，保留原标本的相对位置。</p>'+
    '<p>数据来自 HHMI Janelia FlyEM、剑桥大学、MRC 分子生物学实验室、Google Research 及合作者，采用 <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener">CC BY 4.0</a> 许可。</p>';
  about.showModal();
}
window.addEventListener('hashchange',syncCredits);
about.addEventListener('close',()=>{if(location.hash==='#credits')history.replaceState(history.state,'',location.pathname+location.search);});
syncCredits();
$('closeCredits').addEventListener('click',()=>about.close());
about.addEventListener('click',e=>{if(e.target===about)about.close();});
main().catch(()=>{text('feedback','暂时离线');text('cameraNote','暂时没有画面');text('actionError','没有连上展台，请刷新再试。');});
window.addEventListener('pagehide',()=>{clearTimeout(typingTimer);source?.close();atlas?.destroy();});
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();});
