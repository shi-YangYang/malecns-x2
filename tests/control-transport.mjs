import test from 'node:test';
import assert from 'node:assert/strict';
import {createExhibitClient, FaceRequestError} from '../frontend/src/api/exhibit-client.js';
import {watchExhibitEvents} from '../frontend/src/api/exhibit-events.js';

test('silent link, reconnect handshake, gap and retired-source callbacks',()=>{
  let now=0, job=null;const wires=[],seen=[];
  const clock={now:()=>now,later:(fn,ms)=>job={fn,due:now+ms},cancel:()=>{job=null;}};
  function tick(){const next=job;assert.ok(next);job=null;now=next.due;next.fn();}
  const c=watchExhibitEvents(()=>{
    const w={close(){this.closed=true;}};wires.push(w);return w;
  },{snapshot:s=>seen.push('s'+s.seq),event:e=>seen.push('e'+e.seq),disconnected:()=>seen.push('offline')},clock);
  const emit=(w,r)=>w.onmessage({data:JSON.stringify(r)});
  const snapshot=n=>({kind:'snapshot',seq:n,data:{seq:n,instance:'one'}});
  const delta=n=>({kind:'system',seq:n,instance:'one'});
  const a=wires[0];emit(a,snapshot(10));emit(a,delta(11));emit(a,delta(11));
  now=10000;emit(a,{kind:'heartbeat'});tick();assert.equal(a.closed,undefined);
  tick();assert.ok(a.closed);tick();
  const b=wires[1];emit(a,delta(12));emit(b,snapshot(13));emit(b,delta(15));
  assert.ok(b.closed);tick();const d=wires[2];emit(d,snapshot(17));c.close();
  emit(d,delta(18));assert.equal(job,null);
  assert.deepEqual(seen,['s10','e11','offline','s13','offline','s17']);
});

test('hung snapshot, face receipt and history release callers without resending',async t=>{
  const waits=[],urls=[],never=new Error('no deadline');
  const timeout=AbortSignal.timeout.bind(AbortSignal);
  t.mock.method(AbortSignal,'timeout',ms=>{waits.push(ms);return timeout(5);});
  t.mock.method(globalThis,'fetch',(url,{signal}={})=>{urls.push(url);
    return signal?new Promise((_,fail)=>signal.addEventListener('abort',()=>fail(signal.reason),{once:true})):Promise.reject(never);
  });
  // Node timeout signals do not themselves keep the process alive.
  const hold=setTimeout(()=>{},1000);
  try{
    const c=createExhibitClient();
    await assert.rejects(c.snapshot(false),{name:'TimeoutError'});
    await assert.rejects(c.post('face',{face:'starry'}),FaceRequestError);
    await assert.rejects(c.history({session:'local'},new AbortController().signal),{name:'TimeoutError'});
    assert.deepEqual(urls,['/api/state','/api/face','/api/agent/history']);
    assert.equal(waits.length,3);
  }finally{clearTimeout(hold);}
});
