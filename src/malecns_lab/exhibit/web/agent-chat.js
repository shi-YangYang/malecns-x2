// Only the display owns a composer. View navigation and action suggestions are distinct.
const $=id=>document.getElementById(id);
const regions={left:'左视叶',right:'右视叶',central:'中央脑',vnc:'腹神经索'};
export function bindAgentChat({post,begin,answer,round,clearChat}){
  const form=$('agentForm');if(!form)return null;
  const input=$('agentPrompt'),send=$('agentSend');
  let online=false,busy=false,composing=false,topic=null,history=[],lastUse=0,idleTimer=0;
  function forget(){topic=null;history=[];lastUse=0;clearChat();}
  function touch(){
    if(lastUse&&Date.now()-lastUse>=180000)forget();
    lastUse=Date.now();clearTimeout(idleTimer);idleTimer=setTimeout(forget,180000);
  }
  const lens=$('brainLens');
  new MutationObserver(()=>{
    if(lens.open&&Object.hasOwn(regions,lens.dataset.region)){touch();topic=lens.dataset.region;}
  }).observe(lens,{attributes:true,attributeFilter:['open','data-region']});
  function sync(on=online){
    online=on;input.disabled=!on;send.disabled=!on||busy||!input.value.trim();
    form.setAttribute('aria-busy',String(busy));send.textContent=busy?'回复中':'发送';
  }
  function openRegion(key){
    if(!Object.hasOwn(regions,key)||document.querySelector('dialog[open]'))return false;
    const pin=$('regionPins')?.querySelector('[data-region="'+key+'"]');
    if(!pin||pin.disabled)return false;
    // Use the same accessible activation as keyboard navigation, not a synthetic drag.
    pin.click();return $('brainLens')?.open;
  }
  input.addEventListener('input',()=>sync());
  input.addEventListener('compositionstart',()=>{composing=true;});
  input.addEventListener('compositionend',()=>{composing=false;});
  input.addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.isComposing||composing||e.keyCode===229))e.preventDefault();});
  form.addEventListener('submit',async e=>{
    e.preventDefault();const text=input.value.trim();
    if(!online||busy||composing||!text)return;
    // Never echo unreviewed input into the public transcript (or its ARIA live region).
    const enGuess=/[a-z]/i.test(text)&&!/[\u3400-\u9fff]/.test(text);
    touch();const id='chat-'+crypto.randomUUID(),row=begin(id,enGuess?'A question for Pip':'向点点提问'),started=performance.now();
    busy=true;input.value='';sync();
    const replyBox=row?.querySelector('[data-role="assistant"] .chat-message');
    const pending=document.createElement('span');pending.className='chat-pending';pending.textContent=enGuess?'Thinking…':'正在想…';replyBox?.append(pending);
    try{
      const r=await post('agent/chat',{text,topic,history,round:round()});
      pending.remove();if(!row?.isConnected)return;
      const en=r.lang==='en';row.lang=en?'en':'zh-CN';
      row.querySelector('[data-role="user"] .chat-by').textContent=en?'You':'你';
      row.querySelector('[data-role="assistant"] .chat-by').textContent=en?'Pip':'点点';
      row.querySelector('[data-role="user"] .chat-message').textContent=r.question||(en?'A question for Pip':'向点点提问');
      answer(id,r.text);
      if(r.question){history.push({role:'user',content:r.question.slice(0,180)});history=history.slice(-2);}
      touch();
      if(Object.hasOwn(regions,r.topic)){
        topic=r.topic;
        const look=document.createElement('button');look.type='button';look.className='agent-look';
        look.textContent=en?'Explore the '+({left:'left optic lobe',right:'right optic lobe',central:'central brain',vnc:'ventral nerve cord'})[topic]:'探索'+regions[topic];look.onclick=()=>openRegion(r.topic);replyBox?.append(look);
        if(r.open===r.topic&&!document.hidden&&!input.value&&performance.now()-started<2500)openRegion(r.topic);
      }
    }catch{pending.remove();answer(id,enGuess?'I didn’t get a reply. Please try again when the connection is back.':'这条消息没有收到回复。等连接恢复后再问我吧。');}
    finally{busy=false;sync();}
  });
  return {sync};
}

// Original directional keycaps remain the sole source of a hold/renew/release.
// A note can be dismissed or expire, but never starts anything on arrival.
export function bindSuggestions({post,confirm}){
  const panel=$('agentSuggestion');if(!panel)return null;
  const note=$('suggestionNote'),accept=$('acceptSuggestion'),skip=$('skipSuggestion');
  let shown=null,timer=null,busy=false,marked=null,pressedId=null;
  function clear(){
    clearTimeout(timer);timer=null;shown=null;panel.hidden=true;accept.hidden=true;
    if(marked)delete marked.dataset.suggested;marked=null;
  }
  function sync(state,available){
    const item=state.suggestion, data=state.catalog?.find(row=>row.key===item?.cue);
    const left=item?item.expires*1000-Date.now():0;
    if(!available||!data||!(left>0)){clear();return;}
    if(shown?.id===item.id)return;
    clear();shown=item;const dir=data.group==='基础动作',name=data.label;
    note.textContent=dir?'果蝇建议：按住「'+name+'」确认，松开就停。':'果蝇建议：'+name;
    accept.hidden=dir;accept.disabled=false;accept.textContent='确认'+name;skip.disabled=false;
    if(dir){marked=$(item.cue);if(marked)marked.dataset.suggested='';}
    panel.hidden=false;timer=setTimeout(clear,left);
  }
  accept.addEventListener('pointerdown',()=>{pressedId=shown?.id;});
  accept.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' ')pressedId=shown?.id;});
  accept.onclick=async e=>{
    const item=shown;if(!item||accept.hidden||busy||Date.now()>=item.expires*1000)return;
    const began=pressedId;pressedId=null;
    if((began!=null||e.detail>0)&&began!==item.id)return;
    busy=true;accept.disabled=true;
    try{await confirm(item);}catch{}finally{busy=false;if(shown?.id===item.id)accept.disabled=false;}
  };
  skip.onclick=async()=>{
    const id=shown?.id;if(!id||skip.disabled)return;
    skip.disabled=true;
    try{await post('agent/dismiss',{id});if(shown?.id===id)clear();}
    catch{if(shown?.id===id)skip.disabled=false;}
  };
  return {sync,ticket:cue=>shown?.cue===cue?{suggestion:shown.id}:{}};
}
