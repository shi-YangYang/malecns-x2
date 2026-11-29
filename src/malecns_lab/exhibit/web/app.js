import {setupCockpit,panelConnection} from './cockpit.js';
import {bindDrivePad} from './drive-pad.js';
import {bindAgentChat} from './agent-chat.js';
import {bindConfirmation} from './agent-confirm.js';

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
  backward:'M12 4v16m-7-7 7 7 7-7', stop:'M6 6h12v12H6z',
  play:'m8 4 12 8-12 8z', pulse:'M2 12h5l3-7 4 15 3-8h5',
  rotate:'M20 8c-2-2-5-3-8-3C6 5 2 8 2 12s4 7 10 7 10-3 10-7m-2-8v4h-4',
  robot:'M5 8a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM9 10v2m6-2v2m-5 4h4M2 10v4m20-4v4M12 2v3',
  wave:'M8.4 12.4 5.7 8c-.8-1.3.9-2.4 1.8-1.3l3 3.9L8.4 5.4c-.6-1.5 1.2-2.2 1.9-.8l2.2 4.5-1.1-5.2c-.3-1.4 1.7-1.9 2.1-.3l1.3 5 .2-4.1c.1-1.4 2-1.4 2 .1l.2 6.8 1.2-1.8c.9-1.4 2.7-.2 2 1.3l-2.7 5.6c-1.8 4-6.8 5.5-9.6 2.7l-5.3-5.4c-1.1-1.2.5-2.8 1.8-1.8l3.4 2.6M2.4 7.2l1.1 2.2m15-7 1.6 2.1',
  heart:'M12 20.2 4.1 12.5C-.3 7.9 5.1 2.3 9.6 5.8L12 8l2.4-2.2c4.5-3.5 9.9 2.1 5.5 6.7z',
  spark:'m12 2 2.6 7.4L22 12l-7.4 2.6L12 22l-2.6-7.4L2 12l7.4-2.6z',
  handshake:'m2.2 12.3 3.6-6.8 3.4 1.1m12.6 5.7-3.5-6.8-3 .8m-8.9 9.1-1.8-1.7m4.2-6.5 3.7-1.2c1.5-.5 2.3.3 3.3 1.2l3.7 4.2m-10-3.5-3.4 4c-.9 1.3.9 2.6 2.1 1.5l2.3-2.1 5.4 3.4c1.3.9.3 2.8-1.1 2.1l-3.6-2.1m2.4 4.3-3.8-2.2m1.7 3.6-3.9-2.3',
  clap:'m3.6 14.5 3.8-5c.8-1.1 2.1-.2 1.5.9l-1.2 2.4 4.4-5.7c.8-1 2.2.1 1.4 1.2l-3.2 4.8 4.5-5c.9-1 2.1.2 1.3 1.3l-3.8 4.8 3.9-3.7c1-1 2.2.3 1.3 1.4l-5.1 6.3c-2.3 2.7-5 2.7-7.1.8l-1.7-1.4c-.9-.8-.8-2 .0-3.1zm12.7 5.3c1-.3 1.9-1 2.5-2l2-3.9m-5.9-9.8.6-2.1m2.3 3.4 2.1-1.2',
  salute:'M13 10.4V8.8m-3.4 3.4a3.6 3.6 0 0 0 6.8-.9V8.8m-5.1-.6 4.2-1.3 3.2.5m-6.2-1.7 3.1-.8 2.6.5M3.6 13.7l5.3-6.2 3.9-1.8m-9.2 8 1.5 2c.7.9 1.5 1 2.3.1l3.1-3.1m-4.2 9V19m10.2-5.2 2.6 2.2c1.1.9 1.6 2.1 1.6 4.6',
  bow:'M17.7 10.4a2.1 2.1 0 1 0 4.2 0 2.1 2.1 0 1 0-4.2 0zM16.9 9.6l-5.1-3.1c-1.4-.8-2.6-.4-3.1.9L6.4 13l1.9 8m-1.9-8-2.6 7.8m7.6-11.6 1.8 4.6 4.2 2',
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
let pickerLife;
function mountPresetPicker(groups,filter){
  const trigger=$('presetGroup'),list=$('presetOptions'),root=trigger.parentElement;
  const entries=[['featured','精选动作'],...groups.map(g=>[g,g])];
  // One list and one selection, whether it is an inline arcade selector or a popup.
  pickerLife?.abort();pickerLife=new AbortController();
  const events={signal:pickerLife.signal},wide=matchMedia('(min-width:1280px)');
  let selected=0,inline;
  const options=entries.map(([,name],i)=>{
    const b=document.createElement('button');b.type='button';b.className='picker-option';
    b.setAttribute('role','option');b.setAttribute('aria-selected',String(i===selected));
    b.append(document.createTextNode(name),icon('check'));return b;
  });
  list.replaceChildren(...options);trigger.disabled=!groups.length;
  function tabStop(i){options.forEach((b,j)=>{b.tabIndex=inline&&j===i?0:-1;});}
  function layout(){
    const next=wide.matches&&entries.length>1&&entries.length<=4;
    if(next===inline)return;
    const hadFocus=root.contains(document.activeElement);
    inline=next;root.toggleAttribute('data-inline',inline);root.classList.remove('opens-up');
    // Enter the new layout at the committed selection, without sliding across axes.
    list.removeAttribute('data-glide');list.style.setProperty('--choice-index',selected);
    trigger.hidden=inline;list.hidden=list.inert=!inline;list.style.removeProperty('max-height');
    trigger.setAttribute('aria-expanded','false');list.setAttribute('aria-orientation',inline?'horizontal':'vertical');
    tabStop(selected);if(hadFocus)(inline?options[selected]:trigger).focus({preventScroll:true});
  }
  function place(){
    if(inline||list.hidden)return;
    const r=trigger.getBoundingClientRect(),p=root.closest('.pad').getBoundingClientRect();
    const below=Math.min(innerHeight,p.bottom)-r.bottom-12,above=r.top-Math.max(0,p.top)-12;
    const up=below<list.scrollHeight+2&&above>below;
    root.classList.toggle('opens-up',up);list.style.maxHeight=Math.max(0,up?above:below)+'px';
  }
  function open(){
    if(inline)return;
    list.removeAttribute('data-glide');list.hidden=list.inert=false;trigger.setAttribute('aria-expanded','true');place();
    options[selected].focus({preventScroll:true});options[selected].scrollIntoView({block:'nearest'});
  }
  function close(restore=false){
    if(inline||list.hidden)return;
    trigger.setAttribute('aria-expanded','false');if(restore)trigger.focus({preventScroll:true});
    list.hidden=list.inert=true;
  }
  function choose(i){
    if(i<0||list.inert)return;
    if(i===selected){tabStop(i);close(true);return;}
    options[selected].setAttribute('aria-selected','false');selected=i;
    options[i].setAttribute('aria-selected','true');tabStop(i);
    list.setAttribute('data-glide','');list.style.setProperty('--choice-index',i);
    const [key,name]=entries[i];text('groupName',name);trigger.setAttribute('aria-label','选择动作分类：'+name);
    filter(key,true);close(true);
  }
  trigger.addEventListener('click',()=>list.hidden?open():close(true),events);
  trigger.addEventListener('keydown',e=>{
    if(['ArrowDown','ArrowUp'].includes(e.key)){e.preventDefault();open();}
  },events);
  list.addEventListener('keydown',e=>{
    const i=options.indexOf(document.activeElement),n=options.length;if(i<0)return;
    if(!inline&&e.key==='Escape'){e.preventDefault();close(true);return;}
    if(e.key==='Tab'){if(!inline)close(true);return;}
    if(e.key==='Enter'||e.key===' '){e.preventDefault();choose(i);return;}
    const next={Home:0,End:n-1,[inline?'ArrowRight':'ArrowDown']:(i+1)%n,[inline?'ArrowLeft':'ArrowUp']:(i+n-1)%n}[e.key];
    if(next!==undefined){e.preventDefault();tabStop(next);options[next].focus({preventScroll:inline});}
  },events);
  list.addEventListener('click',e=>choose(options.indexOf(e.target.closest('[role="option"]'))),events);
  document.addEventListener('pointerdown',e=>{if(!root.contains(e.target))close();},events);
  root.addEventListener('focusout',e=>{if(!root.contains(e.relatedTarget)){close();tabStop(selected);}},events);
  wide.addEventListener('change',layout,events);window.addEventListener('resize',place,events);
  layout();filter(entries[selected][0]);
}
let menuInstance=null;
// The gesture picker keeps focus-only arrow navigation and single-click activation.
function bindPresetNavigation(grid){
  if(!grid)return;
  grid.setAttribute('role','group');
  grid.setAttribute('aria-description','方向键选择，回车或空格执行。');
  grid.addEventListener('keydown',e=>{
    const directions={ArrowUp:'forward',ArrowDown:'backward',ArrowLeft:'left',ArrowRight:'right'};
    const from=e.target.closest?.('button[data-cue]'),dir=directions[e.key];
    if(!dir||!from||from.disabled||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
    e.preventDefault();
    if(from.getAttribute('aria-disabled')==='true')return;
    const keys=[...grid.querySelectorAll('button[data-cue]:not([hidden]):enabled:not([aria-disabled="true"])')];
    let next;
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
    next?.focus();
  });
}
bindPresetNavigation($('presetActions'));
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
    mountPresetPicker(groups,(group,changed=false)=>{
      grid.toggleAttribute('data-reveal',changed);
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
  stopping:'正在停止',neutral:'方向已回中',completed:'动作完成',stopped:'已停稳',cancelled:'已取消',yielded:'手柄已接管',held:'这次没动',failed:'未确认完成'};
let state,token,connected=false,submission=null,atlas=null,source=null;
const cockpit=setupCockpit(post);
const connector=$('baseActions')&&panelConnection(()=>post('connect'),()=>state?.environment==='production'&&connected&&!document.hidden&&
  state?.brain==='ready'&&['off','error'].includes(state.target_status)&&!submission&&!busy());
document.addEventListener('visibilitychange',()=>connector?.sync());
const interruptible=new Set(['stimulus','decoded','sent','measured']);
const inFlight=new Set([...interruptible,'stopping']),sendingControls=new Set();
let stoppingId=null,padOwner=null;
const normalKeyUp=new Set(['pointer_up','key_up','direction_change']);
let seenRequest=null;
function text(id,value){const el=$(id);if(el&&el.textContent!==value)el.textContent=value;}
function show(id,yes){const e=$(id);if(e)e.hidden=!yes;}
function busy(){return inFlight.has(state?.current?.phase);}
function myDirection(){
  const c=state?.current,p=padOwner;
  return !!(p&&p.session===state.session&&connected&&!state.halted&&
    (!busy()||kind[c.cue]==='基础动作'&&(c.phase!=='stopping'||c.stop_reason==='release'&&normalKeyUp.has(c.input_cause)))&&
    (p.id===submission?.id||p.id===c?.id||p.previous?.id&&p.previous.id===c?.id||!busy()&&p.admitting));
}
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
function beginTurn(id,cue,live=false,prompt=null){
  if(!chat||!id||turns.has(id))return;
  const follow=atChatEnd(),group=document.createElement('div');
  group.className='chat-turn';group.dataset.requestId=id;
  if(live)group.setAttribute('data-arriving','');
  const user=chatEntry('user','你'),fly=chatEntry('assistant',prompt===null?'果蝇':'点点 · Pip');
  const action=label[cue]??state.catalog?.find(a=>a.key===cue)?.label;
  user.body.textContent=prompt??(action?'发出指令【'+action+'】':'发出动作指令');
  const ink=document.createElement('span'),visible=document.createTextNode(''),spoken=document.createElement('span');
  ink.className='chat-ink';ink.setAttribute('aria-hidden','true');ink.append(visible);
  spoken.className='chat-verbatim';fly.body.append(ink,spoken);group.append(user.row,fly.row);
  turns.set(id,{group,ink,visible,spoken,seen:new Set(),pending:[]});
  chat.querySelector('.chat-empty')?.remove();chat.append(group);
  if(turns.size>8){const [first,oldest]=turns.entries().next().value;oldest.group.remove();turns.delete(first);}
  if(follow)chat.scrollTop=chat.scrollHeight;
  return group;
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
const agentChat=bindAgentChat({post,begin:(id,prompt)=>beginTurn(id,null,true,prompt),
  answer:(id,t)=>appendNarration(id,{time:0,text:t}),
  openNeuron:id=>atlas?.openNeuron(id)??false,
  observation:()=>({round:state?.current?.id??null,windows:state?.current?.frames?.length??0}),
  clearChat:()=>{for(const [id,t] of turns)if(id.startsWith('chat-')){t.group.remove();turns.delete(id);}}});
const driveTransport={
  renew:({id,grip},seq)=>post('renew',{id,grip,seq}),
  release:({id,grip,cause})=>post('release',{id,grip,cause},true),renewMs:150
};
const approval=bindConfirmation({post,...driveTransport,
  gesture:item=>beginRound('cue',{id:crypto.randomUUID().replaceAll('-',''),cue:item.cue,suggestion:item.id}),
  direction:(item,{id,grip})=>beginRound('press',{id,grip,cue:item.cue,suggestion:item.id})});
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
function waitingHint(s){
  if(s.brain==='warming')return '正在准备…';
  if(s.target_status==='error')return s.environment==='production'?'连接暂时中断，正在自动重试…':s.mode==='dev'?'仿真未连接':'机器人未连接';
  if(['off','starting'].includes(s.target_status))return s.mode==='real'?'正在连接机器人…':'正在连接仿真…';
  if(s.mode!=='real'||s.target_status!=='waiting')return '';
  if(s.wireless_connected===false)return '等待无线连接…';
  const why=s.target_error||'等待机器人就绪';
  if(why.includes('运控报告 SAFE'))return '机器人处于保护状态，方向键暂未开放';
  return why;
}
function render(){
  if(!state)return;
  const focused=document.activeElement;
  buildMenu();
  const cur=state.current, ready=state.target_status==='ready'&&state.brain==='ready', pending=busy();
  const active=connected&&!state.halted&&interruptible.has(cur?.phase);
  if(!pending||state.halted||stoppingId!==cur?.id)stoppingId=null;
  const unavailable=!connected||!ready||state.halted, locked=!!submission||pending;
  if(unavailable||padOwner&&padOwner.session!==state.session)padOwner=null;
  const steering=myDirection();
  const cue=active?cur.cue:!unavailable?submission?.cue:null;
  const expired=cur?.result?.end==='expired';
  const drift=cur?.stop_reason==='heading_guard'||cur?.feedback?.drive_end==='heading_guard'||cur?.result?.end==='heading_guard';
  const nextCue=steering&&cur&&padOwner.down&&padOwner.previous?.id===cur.id?padOwner.cue:null;
  const hint=nextCue?'切换到：'+label[nextCue]:cur?.phase==='stopping'?(drift?'方向偏了，正在收步…':state.environment==='production'&&kind[cur.cue]!=='基础动作'?'正在等待肢体动作结束…':steering?'松开已回中，可按其他方向':'正在停止…'):state.halted?'互动已暂停':
    cue?'本轮动作：'+label[cue]:!unavailable&&expired?'按住信号中断，松开后再按':!unavailable&&drift&&cur?.phase==='stopped'?'已站稳，松开再按就能继续':!unavailable?'点按控制':waitingHint(state);
  text('readiness',!connected?'正在连接展台…':state.wireless_connected?['无线已连接',hint].filter(Boolean).join(' · '):hint);
  for(const b of document.querySelectorAll('[data-cue]')){
    const presetLocked=state.mode==='real' && b.closest('#presetActions') && !state.real_presets_ready;
    setKeyLock(b,unavailable||!!presetLocked,locked&&!(steering&&b.closest('#baseActions')));
    b.classList.toggle('chosen',nextCue?nextCue===b.dataset.cue:active&&cur.cue===b.dataset.cue);
  }
  if($('stop'))$('stop').disabled=!(active||steering&&padOwner.down)||stoppingId===cur?.id;
  if($('resume'))setKeyLock($('resume'),!connected,sendingControls.has('resume'));
  show('resume',state.halted&&!pending&&ready);
  // These controls can disappear under a visitor's finger or keyboard focus.
  // Return to the status, not to a key that Enter could inadvertently execute.
  if(['resume','stop'].includes(focused?.id)&&(focused.hidden||focused.disabled)&&
     (document.activeElement===focused||document.activeElement===document.body))
    $('readiness').parentElement.focus({preventScroll:true});
  text('decoded',cur?.decoded?label[cur.decoded]||'—':cur?.phase==='held'?'没听清':'—');
  text('feedback',!connected?'正在连接':state.brain==='error'||state.target_status==='error'?'暂时离线':!cur?(state.halted?'互动已暂停':'等待互动'):cur.cue==='idle'&&cur.phase==='sent'?'正在站稳':phaseText[cur.phase]||'等待回应');
  document.body.dataset.requestId=cur?.id??'';document.body.dataset.phase=cur?.phase??'idle';
  if($('atlas'))document.body.toggleAttribute('data-atlas-idle',connected&&state.brain==='ready'&&!pending);
  cockpit?.sync(state,connected);
  connector?.sync(ready);
  agentChat?.sync(connected);
  approval?.sync(state,connected&&!unavailable&&!locked,connected&&!unavailable);
}
function directionNotice(d){
  const reason=d?.message;
  if(d?.end==='link_lost')return '无线连接中断，没收到机器人最后的回执。正在自动重连。';
  if(d?.receipt_recovered&&d?.stopped)return '机器人已回报停稳。无线连接正在恢复。';
  if(d?.phase==='yielded')return '手柄已接管。等机器人站稳，再重新按方向键。';
  if(d?.phase!=='failed'&&['pointer_cancel','lost_capture','contact_lost','left_key','focus_lost','page_hidden'].includes(d?.input_cause))
    return '触摸或焦点已离开，本次按住已结束。松开后重新按住。';
  if(state.mode==='real' && typeof reason==='string'){
    if(reason.includes('起步')||reason.includes('持续行走'))return '机器人没能持续行走，本轮已结束。';
    if(reason.includes('首条指令未收到'))return '机器人没有确认本次控制权，本轮已结束。';
    if(reason.includes('偏航'))return '机器人偏离了开始时的朝向，已停止发送方向指令。';
    if(reason.startsWith('已停稳，未确认'))return reason;
  }
  return d?.phase==='failed'?'这次没能确认动作完成，请稍后再试。':'';
}
function apply(ev){
  if(ev.kind==='snapshot'){if(ev.data.instance!==state.instance){location.reload();return;}adoptSnapshot(ev.data);render();return;}
  if(ev.instance!==state.instance){location.reload();return;}
  if(ev.seq<=state.seq)return;
  state.seq=ev.seq;const d=ev.data, rid=ev.request_id;
  if(ev.kind==='face_preview'){cockpit?.agentPreview(d);return;}
  if(ev.kind==='system'||ev.kind==='suggestion') Object.assign(state,d);
  else if(ev.kind==='stimulus'){
    if(rid===submission?.id)submission=null;
    seenRequest=rid;
    state.current={id:rid,cue:d.cue,phase:'stimulus',frames:[],decoded:null,feedback:null};
    beginTurn(rid,d.cue,true);
    atlas?.clear();text('actionError','');
  }else if(ev.kind==='stop'){
    approval?.end();drivePad?.end();state.halted=true;if(rid && state.current?.id===rid) state.current.phase='stopping';
  }else if(ev.kind==='release'){
    drivePad?.end(rid);approval?.end(rid);if(state.current?.id===rid)Object.assign(state.current,{phase:'stopping',stop_reason:d.reason,input_cause:d.input_cause});
  }else if(ev.kind==='message'){
    appendNarration(rid,d);
  }else if(rid && state.current?.id===rid){
    const c=state.current;
    if(ev.kind==='activity'){c.frames.push(d);atlas?.setFrame(d);}
    if(ev.kind==='decoded'){c.decoded=d.decoded;c.phase='decoded';}
    if(ev.kind==='dispatched') c.phase='sent';
    if(ev.kind==='feedback'){c.feedback=d;c.phase=d.phase;}
    if(ev.kind==='terminal'){drivePad?.end(rid);approval?.end(rid);c.phase=d.phase;c.result=d;text('actionError',directionNotice(d));}
  }
  render();
}
async function post(route,payload={},keepalive=false){
  const response=await fetch('/api/'+route,{method:'POST',keepalive,...(route==='connect'?{signal:AbortSignal.timeout(6500)}:{}),headers:{'Content-Type':'application/json','X-Exhibit-Token':token},body:JSON.stringify(payload)});
  const data=await response.json();
  if(!response.ok)throw new Error(response.status===409?(payload.suggestion?'这条建议已失效，请重新选择动作。':'请等当前动作结束，或先恢复互动。'):'操作未送达，请稍后再试。');
  return data;
}
const canPress=b=>!!b&&!b.disabled&&!b.hidden&&!b.hasAttribute('aria-disabled')&&!submission&&!busy()&&connected;
async function beginRound(route,payload){
  const req={id:payload.id,cue:payload.cue,from:state.seq,accepted:false};
  submission=req;text('actionError','');render();
  try{await post(route,{...payload,session:state.session});req.accepted=true;}
  catch(e){if(submission===req){submission=null;text('actionError',e.message);render();}throw e;}
}
const drivePad=bindDrivePad($('baseActions'),{...driveTransport,
  canPress:b=>!!b&&!b.disabled&&!b.hidden&&!b.hasAttribute('aria-disabled')&&connected&&
    ((!submission&&!busy())||myDirection()),
  press:async({cue,id,grip})=>{
    const last=padOwner, prior=last?.request?last:last?.waitingOn;
    const previous=prior&&(busy()||submission||last.admitting)&&myDirection()?{id:prior.id,grip:prior.grip}:null;
    const owner=padOwner={id,grip,cue,session:state.session,previous,waitingOn:prior,down:true,admitting:true};
    try{
      // Order two very fast DOWN requests, not their movements. Releasing the
      // second key while the first POST is in flight discards the second DOWN.
      if(previous&&prior.request&&prior.admitting){
        await prior.request;
        if(padOwner!==owner||!owner.down||document.hidden||state.session!==owner.session)return;
      }
      owner.waitingOn=null;
      owner.request=beginRound('press',{cue,id,grip,...(previous?{previous}:{})});
      await owner.request;
    }catch(error){if(padOwner===owner)padOwner=null;throw error;}
    finally{owner.admitting=false;render();}
  },
  onEnd:h=>{
    if(padOwner?.id!==h.id)return;
    if(normalKeyUp.has(h.cause))padOwner.down=false;
    else padOwner=null;
    if(submission?.id===h.id&&state.current?.id!==h.id&&(!padOwner||padOwner.previous))submission=null;
    render();
  }
});
document.addEventListener('click',e=>{
  // Ignore synthesized clicks on direction keys, including the click following a release.
  const b=e.target.closest?.('#presetActions [data-cue]');if(!canPress(b))return;
  beginRound('cue',{id:crypto.randomUUID().replaceAll('-',''),cue:b.dataset.cue}).catch(()=>{});
});
for(const id of ['stop','resume']) if($(id)) $(id).addEventListener('click',async()=>{
  if($(id).disabled||$(id).hidden||$(id).hasAttribute('aria-disabled'))return;
  const rid=state.current?.id;
  if(id==='stop')stoppingId=rid;else sendingControls.add(id);
  render();text('actionError','');
  try{await post(id);}
  catch(e){if(id==='stop'&&stoppingId===rid)stoppingId=null;text('actionError',e.message);}
  finally{sendingControls.delete(id);render();}
});
async function main(){
  const r=await fetch($('agentForm')?'/api/state?view=display':'/api/state');if(!r.ok)throw new Error('控制服务未连接');
  const s=await r.json();if(leaving)return;token=s.token;delete s.token;show('cloudNote',!!s.cloud_chat);adoptSnapshot(s);render();
  source=new EventSource('/api/events?since='+state.seq+($('baseActions')?'&view=control':''));
  source.onopen=()=>{connected=true;render();};
  source.onerror=()=>{connected=false;drivePad?.end();render();};
  source.onmessage=e=>apply(JSON.parse(e.data));
  if($('atlas')){
    try{
      const {createAtlas}=await import('./atlas.js');
      atlas=await createAtlas($('atlas'));
      const latest=state.current?.frames?.at(-1);
      if(busy() && latest)atlas.setFrame(latest);
    }catch(e){text('atlasError',e.message);}
  }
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
about.addEventListener('close',()=>{if(!about.open&&location.hash==='#credits')history.replaceState(history.state,'',location.pathname+location.search);});
syncCredits();
$('closeCredits').addEventListener('click',()=>about.close());
about.addEventListener('click',e=>{if(e.target===about)about.close();});
let bootTimer,bootFailures=0,leaving=false;
async function openScreen(){
  if(document.hidden||leaving)return;
  try{await main();}
  catch{if(!leaving){
    text('readiness','正在重新连接展台…');text('cameraNote','暂时没有画面');
    bootTimer=setTimeout(startScreen,[5000,10000,20000,30000][Math.min(bootFailures++,3)]);
  }}
}
let booting=false;
async function startScreen(){if(booting||source||leaving)return;clearTimeout(bootTimer);booting=true;
  try{await openScreen();}finally{booting=false;}}
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&!source)startScreen();});
startScreen();
window.addEventListener('pagehide',()=>{leaving=true;clearTimeout(bootTimer);connector?.destroy();clearTimeout(typingTimer);source?.close();atlas?.destroy();cockpit?.destroy();});
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();});
