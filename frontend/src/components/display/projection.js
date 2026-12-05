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
      if(document.body.hasAttribute('data-autonomous'))return;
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
    document.querySelector('.screen-nav[href="/control"]').addEventListener('click',async e=>{
      if(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey||e.button!==0)return;
      e.preventDefault();if(departing)return;
      departing=true;clearTimeout(timer);const url=e.currentTarget.href;
      // Flush a rapid last rotation/Back before navigating, but never trap a visitor offline.
      const flush=async()=>{await current;if(!superseded&&!stop.signal.aborted)await publish();};
      try{await Promise.race([flush(),new Promise(done=>setTimeout(done,350))]);}
      catch{}if(!stop.signal.aborted)location.assign(url);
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
