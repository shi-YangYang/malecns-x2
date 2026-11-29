import assert from 'node:assert/strict';
import test from 'node:test';
import {consumeAgentStream} from '../frontend/src/api/agent-stream.js';

const headers={'Content-Type':'application/x-ndjson; charset=utf-8'};
const encoder=new TextEncoder();
const event=f=>encoder.encode(JSON.stringify(f)+'\n');
test('partial UTF-8, early text, and exactly one completed answer',async()=>{
  let pipe, seen=[];
  const body=new ReadableStream({start(c){pipe=c;}});
  let notify;
  const first=new Promise(resolve=>{notify=resolve;});
  const answer=consumeAgentStream(new Response(body,{headers}),f=>{seen.push(f);if(f.type==='delta')notify();});
  pipe.enqueue(event({type:'status',state:'thinking'}));
  const piece=event({type:'delta',text:'果蝇🪰'});
  for (const b of piece)pipe.enqueue(Uint8Array.of(b));
  await first;
  assert.deepEqual(seen,[{type:'status',state:'thinking'},{type:'delta',text:'果蝇🪰'}]);
  pipe.enqueue(event({type:'done',reply:{text:'果蝇🪰'}}));pipe.close();
  assert.deepEqual(await answer,{text:'果蝇🪰'});
});
test('partial text, missing terminal and provider errors never look complete',async()=>{
  for(const tail of ['', '{"type":"do', '{"type":"error","code":"timeout"}\n']){
    const body='{"type":"delta","text":"半句"}\n'+tail;
    await assert.rejects(consumeAgentStream(new Response(body,{headers}),()=>{}));
  }
});
