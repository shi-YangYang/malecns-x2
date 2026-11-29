// Only the display owns a composer. View navigation and action suggestions are distinct.
import {message} from '../shared/message.js';
const $=id=>document.getElementById(id);
const regions={left:'左视叶',right:'右视叶',central:'中央脑',vnc:'腹神经索'};
export function bindAgentChat({stream,begin,write,observation,openNeuron,clearChat,discard}){
  const form=$('agentForm');if(!form)return null;
  const input=$('agentPrompt'),send=$('agentSend');
  let online=false,busy=false,composing=false,topic=null,history=[],lastUse=0,idleTimer=0;
  // The lens is modal: remember the last region so visitors can close it to type "here".
  // The bookmark is opaque; measured values never come from the browser's chat history.
  let view=null,focus=null,forgottenRound=null,viewRevision=0;
  let current=null;
  function forget(){if(busy)return;forgottenRound=observation().round;topic=view=focus=null;history=[];lastUse=0;clearChat();}
  function touch(){
    if(!busy&&lastUse&&Date.now()-lastUse>=180000)forget();
    lastUse=Date.now();clearTimeout(idleTimer);idleTimer=setTimeout(forget,180000);
  }
  const lens=$('brainLens');
  new MutationObserver(()=>{
    if(!lens.open)return;
    const k=lens.dataset.region;
    if(k==='projection'||Object.hasOwn(regions,k)){touch();viewRevision++;view=k;topic=Object.hasOwn(regions,k)?k:null;}
  }).observe(lens,{attributes:true,attributeFilter:['open','data-region']});
  function sync(on=online){
    if(!on)current?.abort();
    online=on;input.disabled=!on;send.disabled=!on||busy||composing||!input.value.trim();
    form.setAttribute('aria-busy',String(busy));
    const caption=busy?'回复中':'发送';
    if(send.title!==caption){send.title=caption;send.setAttribute('aria-label',caption);}
  }
  function openRegion(key){
    if(!Object.hasOwn(regions,key)||document.querySelector('dialog[open]'))return false;
    const pin=$('regionPins')?.querySelector('[data-region="'+key+'"]');
    if(!pin||pin.disabled)return false;
    // Use the same accessible activation as keyboard navigation, not a synthetic drag.
    pin.click();return $('brainLens')?.open;
  }
  function fitDraft(){
    input.style.removeProperty('height');
    if(input.value)input.style.height=input.scrollHeight+'px'; // CSS caps long drafts; the textarea then scrolls.
  }
  input.addEventListener('input',()=>{fitDraft();sync();});
  window.addEventListener('resize',fitDraft);
  input.parentElement.addEventListener('click',e=>{
    if(e.target===e.currentTarget && !input.disabled)input.focus();
  });
  input.addEventListener('compositionstart',()=>{composing=true;sync();});
  input.addEventListener('compositionend',()=>{composing=false;sync();});
  input.addEventListener('keydown',e=>{
    if(e.key!=='Enter'||e.shiftKey||e.isComposing||composing||e.keyCode===229)return;
    e.preventDefault();
    if(!e.repeat&&!send.disabled)form.requestSubmit(send);
  });
  window.addEventListener('pagehide',()=>current?.abort());
  form.addEventListener('submit',async e=>{
    e.preventDefault();const text=input.value.trim();
    if(!online||busy||composing||!text)return;
    // Keep the visitor's wording in the conversation. r.question is a compact
    // system label for tools and receipts, not a replacement for what they typed.
    const enGuess=/[a-z]/i.test(text)&&!/[\u3400-\u9fff]/.test(text);
    touch();const id='chat-'+crypto.randomUUID(),row=begin(id,text),atView=viewRevision;
    const controller=new AbortController();current=controller;
    busy=true;input.value='';fitDraft();sync();
    const replyBox=row?.querySelector('[data-role="assistant"] .chat-message');
    const pending=document.createElement('span');pending.className='chat-pending';pending.setAttribute('role','status');pending.textContent=enGuess?'Thinking…':'思考中…';replyBox?.append(pending);
    try{
      const observed=observation();
      if(observed.round===forgottenRound){observed.round=null;observed.windows=0;}
      let started=false;
      const r=await stream({turn:id.slice(5).replaceAll('-',''),text,topic,view,history,focus,...observed},frame=>{
        if(controller.signal.aborted || !row?.isConnected)return;
        if(frame.type==='delta'){
          if(!started){
            started=true;pending.textContent=enGuess?'Replying…':'回复中…';pending.classList.add('reply-state');
            row.querySelector('[data-role="assistant"] .chat-by')?.append(pending);
          }
          write(id,frame.text);
        }else if(frame.state==='working')pending.textContent=enGuess?'Checking the exhibit…':'正在确认…';
      },controller.signal);
      pending.remove();if(!row?.isConnected||controller.signal.aborted){discard(id);return;}
      focus=typeof r.focus==='string'?r.focus:null;
      if(Object.hasOwn(regions,r.subject))topic=r.subject;
      const en=r.lang==='en';row.lang=en?'en':'zh-CN';
      row.querySelector('[data-role="user"] .chat-by').textContent=en?'You':'你';
      row.querySelector('[data-role="assistant"] .chat-by').textContent=en?'Pip':'点点';
      write(id,r.text,true);
      history.push({role:'user',content:text});history=history.slice(-2);
      const canOpen=()=>online&&!document.hidden&&!input.value&&viewRevision===atView&&!document.querySelector('dialog[open]');
      const cells=r.cell?[r.cell]:(Array.isArray(r.cells)?r.cells:[]);
      for(const cell of cells){
        if(!/^[1-9]\d{0,15}$/.test(cell?.id))continue;
        const look=document.createElement('button');look.type='button';look.className='agent-look';
        look.textContent=(en?'Open ':'打开 ')+(cell.type?cell.type+' · ':'')+cell.id;
        look.onclick=()=>openNeuron(cell.id);replyBox?.append(look);
      }
      if(r.cell&&canOpen())openNeuron(r.cell.id);
      if(Object.hasOwn(regions,r.topic)){
        topic=r.topic;
        const look=document.createElement('button');look.type='button';look.className='agent-look';
        look.textContent=en?'Explore the '+({left:'left optic lobe',right:'right optic lobe',central:'central brain',vnc:'ventral nerve cord'})[topic]:'探索'+regions[topic];look.onclick=()=>openRegion(r.topic);replyBox?.append(look);
        if(r.open===r.topic&&canOpen())openRegion(r.topic);
      }
    }catch{
      pending.remove();
      if(!row?.isConnected)return;
      discard(id);
      if(controller.signal.aborted)return;
      message.error(enGuess?'No reply from Pip. Try again when the connection is back.':'点点暂时没能回复，请稍后再问。', {key:'chat',lang:enGuess?'en':'zh-CN'});
    }
    finally{current=null;touch();busy=false;sync();}
  });
  return {sync};
}
