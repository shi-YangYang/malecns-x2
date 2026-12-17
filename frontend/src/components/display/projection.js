// Two independent kiosk windows can use different browser profiles and resolutions.
// Project only the atlas scene and locale. Conversations stay on the touchscreen.
import {getLocale} from '../../shared/locale.js';

export function mountProjection({wall,atlas,client,setLanguage}) {
  const stop=new AbortController();
  let timer,writer,revision=-1,lastScene='';
  const later=(fn,ms)=>{if(!stop.signal.aborted)timer=setTimeout(fn,ms);};
  if(!wall){
    let current=null,departing=false,superseded=false;
    async function publish(){
      if(!writer){
        const res=await client.project({open:true},stop.signal);if(!res.ok)throw Error();
        const init=await res.json();writer=init.writer;
        if(init.scene&&!stop.signal.aborted)atlas.applyPublicView(init.scene);
      }
      const scene={...atlas.publicView(),lang:getLocale()},s=JSON.stringify(scene);
      if(s===lastScene)return;
      const res=await client.project({writer,scene},stop.signal);
      if(res.status===409){
        const reason=await res.json().catch(()=>({}));
        if(reason.code!=='mode_changed')superseded=true;
        return;
      }
      if(!res.ok)throw Error();
      lastScene=s;
    }
    async function sample(){
      let delay=document.hidden?400:65;
      try{if(!document.hidden)await (current=publish());}
      catch{delay=900;}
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
        revision=s.rev;
      }catch{delay=900;}
      later(read,delay);
    }
    read();
  }
  return ()=>{stop.abort();clearTimeout(timer);};
}
