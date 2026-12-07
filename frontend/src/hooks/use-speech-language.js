// One writer per interactive page. A slow acknowledgement may never suppress a newer choice.
import {getLocale} from '../shared/locale.js';
export function useSpeechLanguage(post, isDisplay) {
  let online=false, session, confirmed=null, sending=false, timer;
  async function sync() {
    if (!online || document.hidden || sending || confirmed===getLocale()) return;
    clearTimeout(timer);
    const language=getLocale(), at=session;
    sending=true;
    try {
      const reply=await post(isDisplay?'agent/speech-language':'speech-language',{language});
      if(reply.synced && online && session===at) confirmed=language;
    } catch { /* Only the preference is retried, never a robot command. */ }
    finally {
      sending=false;
      if(online && !document.hidden && (confirmed!==getLocale() || language!==getLocale())) {
        if(language!==getLocale()) confirmed=null;
        timer=setTimeout(sync,language!==getLocale()?0:5000);
      }
    }
  }
  window.addEventListener('exhibit:language',()=>{confirmed=null;void sync();});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden){confirmed=null;void sync();}});
  return (on,id)=>{
    if(session===id && online===on)return;
    session=id;online=on;confirmed=null;clearTimeout(timer);void sync();
  };
}
