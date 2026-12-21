// A TCP connection is not a readiness signal. Each new stream starts with a
// current snapshot; only contiguous events from that stream may update it.
const QUIET_MS = 24000; // Three of the server's eight-second idle heartbeats.
export function watchExhibitEvents(open, {snapshot, event, disconnected, energy},
  {now=()=>performance.now(), later=setTimeout, cancel=clearTimeout}={}) {
  let wire=null, timer, closed=false, failures=0;
  function retry(owner) {
    if (closed || owner !== wire) return;
    wire=null; owner?.close(); cancel(timer);
    disconnected();
    if (!closed) timer=later(start, [800,1600,3200,6400,10000][Math.min(failures++,4)]);
  }
  function start() {
    if (closed) return;
    let owner;
    try { owner=wire=open(); } catch { retry(null); return; }
    let last=now(), instance=null, seq=-1;
    function check() {
      if (closed || owner!==wire) return;
      const left=QUIET_MS-(now()-last);
      if (left<=0) retry(owner); else timer=later(check,left);
    }
    timer=later(check,QUIET_MS);
    owner.onerror=()=>retry(owner);
    owner.onmessage=({data})=>{
      if (closed || owner!==wire) return;
      let row;
      try { row=JSON.parse(data); } catch { retry(owner); return; }
      if (row?.kind==='snapshot') {
        const s=row.data;
        if (!s?.instance || !Number.isSafeInteger(s.seq) || s.seq<0 || s.seq!==row.seq ||
            (instance===s.instance && s.seq<seq)) { retry(owner); return; }
        instance=s.instance; seq=s.seq; last=now(); failures=0;
        snapshot(s);
      } else if (instance && row?.kind==='heartbeat') {
        last=now();
        if (row.energy !== undefined) energy?.(row.energy);
      } else if (!instance || row?.instance!==instance || !Number.isSafeInteger(row.seq) || row.seq>seq+1) {
        retry(owner);
      } else if (row.seq===seq+1) {
        seq=row.seq; last=now(); event(row);
      }
    };
  }
  start();
  return {close(){closed=true;cancel(timer);wire?.close();wire=null;}};
}
