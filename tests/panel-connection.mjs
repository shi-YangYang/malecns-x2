import test from 'node:test';
import assert from 'node:assert/strict';
import {panelConnection} from '../frontend/src/components/control/cockpit.js';

test('one visible panel, one request; bounded backoff, pause when hidden, no action replay',async()=>{
  let now=0,visible=true,job=null,finish;
  const attempts=[];
  const clock={now:()=>now,later:(fn,ms)=>{assert.equal(job,null);job={fn,ms};return 1;},cancel:()=>{job=null;}};
  const conn=panelConnection(()=>{attempts.push(now);return new Promise((_,reject)=>{finish=reject;});},()=>visible,clock);
  conn.sync();conn.sync();
  for(const delay of [0,5000,10000,20000,30000]){
    assert.equal(job.ms,delay);now+=delay;
    const fn=job.fn;job=null;const pending=fn();conn.sync();assert.equal(job,null);
    finish(Error('offline'));await pending;
  }
  assert.deepEqual(attempts,[0,5000,15000,35000,65000]);assert.equal(job.ms,30000);
  visible=false;conn.sync();assert.equal(job,null);
  now+=60000;visible=true;conn.sync();assert.equal(job.ms,0);
  conn.destroy();assert.equal(job,null);
});
