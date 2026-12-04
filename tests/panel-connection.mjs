import test from 'node:test';
import assert from 'node:assert/strict';
import {panelConnection, actionNotice, panelLocks} from '../frontend/src/components/control/cockpit.js';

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

test('late connect reply cannot restore the penalty of a recovered outage',async()=>{
  let eligible=true,job,finish;
  const clock={now:()=>100,later:(fn,ms)=>(job={fn,ms}),cancel:()=>{job=null;}};
  const c=panelConnection(()=>new Promise(r=>{finish=r;}),()=>eligible,clock);
  c.sync();const first=job.fn();job=null;
  eligible=false;c.sync(true);eligible=true;c.sync();
  finish({retry_after_ms:30000});await first;
  assert.equal(job.ms,0);c.destroy();
});

test('a normal short release is quiet only with a positive standstill receipt', () => {
  const stop={phase:'stopped',stopped:true,end:'release',message:'已停稳，未确认持续位移。'};
  assert.equal(actionNotice('real',stop),'');
  assert.equal(actionNotice('real',{...stop,message:'已停稳，未确认向所选方向转动。'}),'');
  assert.match(actionNotice('real',{phase:'failed',message:'未确认真机停稳'}),/尚未收到停稳回执/);
  assert.match(actionNotice('real',{phase:'failed',message:'动作已播放，未确认机器人停稳'}),/未确认机器人停稳/);
  assert.match(actionNotice('real',{...stop,phase:'failed',stopped:false,end:'link_lost'}),/无线连接中断/);
  assert.match(actionNotice('real',{...stop,phase:'yielded',stopped:false}),/手柄已接管/);
});

test('panel locks are asymmetric, including before SSE and just after local UP', () => {
  assert.equal(actionNotice('real',{phase:'cancelled',end:'arena_boundary',message:'已到活动区边界，请松开方向键'}),'已到活动区边界，请松开方向键');
  assert.equal(actionNotice('real',{phase:'not_started',message:'运控未接受本次动作。'}),'运控未接受本次动作。');
  for (const bits of [{localHeld:true},{remoteDrive:true}])
    assert.deepEqual(panelLocks(bits),{drive:true,preset:true,face:true});
  for (const bits of [{remoteDrive:true,localReleased:true},{remoteDrive:true,normalRelease:true}])
    assert.deepEqual(panelLocks(bits),{drive:false,preset:false,face:false});
  for (const bits of [{preset:true},{face:true}]) assert.equal(panelLocks(bits).drive,false);
  assert.equal(actionNotice('real',{phase:'released',end:'release',stopped:false,message:'方向输入已结束。'}),'');
});
