// Two independent kiosk windows can use different browser profiles and resolutions.
// Transport only the public display state, never DOM events, camera images or player commands.
import {getLocale} from '../../shared/locale.js';

function visitorCards(chat) {
  const box=chat.getBoundingClientRect();
  const all=Array.from(chat.children);
  let first=all.findIndex(n=>n.getBoundingClientRect().bottom>box.top);
  if(first<0)first=all.length;
  const start=Math.max(0,Math.min(first-1,all.length-8));
  const rows=all.slice(start,start+8).map(n=>{
    const ink=n.querySelector('.chat-ink');
    return [n.dataset.requestId,n.querySelector('[data-role=user] .chat-message').textContent.slice(0,8192),
      ink.textContent.slice(0,8192),ink.lang==='en'?'en':'zh',ink.hidden];
  });
  const span=chat.scrollHeight-chat.clientHeight;
  const at=all[first],r=at?.getBoundingClientRect();
  return {rows,anchor:at?.dataset.requestId??null,
    scroll:Math.max(0,Math.min(1,r?.height?(box.top-r.top)/r.height:0)),bottom:span-chat.scrollTop<3};
}

export function mountProjection({wall,atlas,client,feed,setLanguage}) {
  const chat=document.getElementById('chat'),stop=new AbortController();
  let timer,writer,revision=-1,lastScene='',lastChat='',dirty=true;
  const observe=new MutationObserver(()=>{dirty=true;});
  const scrolled=()=>{dirty=true;};
  const later=(fn,ms)=>{if(!stop.signal.aborted)timer=setTimeout(fn,ms);};
  if(!wall){
    observe.observe(chat,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['hidden']});
    chat.addEventListener('scroll',scrolled,{passive:true,signal:stop.signal});
    let current=null,departing=false,superseded=false;
    async function publish(){
      if(!writer){
        const res=await client.project({open:true},stop.signal);if(!res.ok)throw Error();
        const init=await res.json();writer=init.writer;
        if(init.scene&&!stop.signal.aborted)atlas.applyPublicView(init.scene);
      }
      const scene={...atlas.publicView(),lang:getLocale()},s=JSON.stringify(scene);
      const update={writer};if(s!==lastScene)update.scene=scene;
      let c=lastChat;
      if(dirty){
        dirty=false;
        const state=visitorCards(chat);c=JSON.stringify(state);
        if(c!==lastChat)update.chat=state;
      }
      if(update.scene||update.chat){
        const res=await client.project(update,stop.signal);
        if(res.status===409){
          const reason=await res.json().catch(()=>({}));
          if(reason.code==='mode_changed')dirty=true;else superseded=true;
          return;
        }
        if(!res.ok)throw Error();
        lastScene=s;lastChat=c;
      }
    }
    async function sample(){
      let delay=document.hidden?400:65;
      try{if(!document.hidden)await (current=publish());}
      catch{dirty=true;delay=900;}
      finally{current=null;}
      if(!departing&&!superseded)later(sample,delay);
    }
    window.addEventListener('exhibit:before-navigate',e=>{
      departing=true;clearTimeout(timer);
      // Flush a visitor's last rotation before the shared transition changes pages.
      e.detail.waitUntil((async()=>{await current;if(!superseded&&!stop.signal.aborted)await publish();})());
    },{signal:stop.signal});
    sample();
  }else{
    async function read(){
      let delay=0;
      try{
        const s=await client.projection(revision,stop.signal);
        if(stop.signal.aborted)return;
        if(s.scene){setLanguage(s.scene.lang);atlas.applyPublicView(s.scene);}
        if(s.chat)feed.projectTranscript(s.chat);
        revision=s.rev;
      }catch{delay=900;}
      later(read,delay);
    }
    read();
  }
  return ()=>{stop.abort();clearTimeout(timer);observe.disconnect();};
}
