// Connect-only scheduler. Render/SSE events, multiple visibility changes and a slow
// request all share one timer. A server retry deadline is authoritative across tabs.
export function usePanelConnection(ensure, eligible, {now=()=>performance.now(), later=setTimeout, cancel=clearTimeout}={}){
  let timer=null, due=0, inFlight=false, disposed=false, failures=0, generation=0;
  function sync(ready=false){
    if(ready){if(inFlight)generation++;failures=0;due=0;}
    if(disposed||!eligible()){
      if(timer!==null){cancel(timer);timer=null;}
      return;
    }
    if(timer!==null||inFlight)return;
    timer=later(async()=>{
      timer=null;
      if(disposed||!eligible())return;
      inFlight=true;
      const attempt=generation;
      const delay=[5000,10000,20000,30000][Math.min(failures++,3)];
      try{
        const reply=await ensure();
        if(attempt===generation)due=now()+Math.max(1000,reply.retry_after_ms||delay);
      }catch{if(attempt===generation)due=now()+delay;}
      finally{inFlight=false;sync();}
    },Math.max(0,due-now()));
  }
  return {sync,destroy(){disposed=true;sync();}};
}
