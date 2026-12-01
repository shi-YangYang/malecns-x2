// Runs in a real browser with the production markup, composer, feed and stream decoder.
// Manually settled replies let each check choose the exact order of input and network events.
import {bindAgentChat} from '/static/components/display/agent-chat.js';
import {createActivityFeed} from '/static/components/display/activity-feed.js';
import {consumeAgentStream} from '/static/api/agent-stream.js';
import {message} from '/static/components/shared/message.js';

const template = document.body.cloneNode(true), results = [];
const check = (condition, why) => { if (!condition) throw new Error(why); };
function screen(options = {}) {
  message.destroy();
  document.body.replaceChildren(...template.cloneNode(true).childNodes);
  const $ = id => document.getElementById(id);
  const form = $('agentForm'), input = $('agentPrompt'), feed = createActivityFeed($('chat'), String);
  const calls = [], opens = [], retired = [];
  const client = bindAgentChat({
    stream: (req, frame, signal) => new Promise((done, fail) => calls.push({req, frame, signal, done, fail})),
    begin: (id, text) => feed.beginTurn(id, null, true, text), write: feed.writeReply, onNarrating: feed.onNarrating,
    observation: () => ({round:'exhibit-round', windows:2}), openNeuron: id => opens.push(id),
    clearAll:feed.clearAll, clearVisitorTurns:feed.clearVisitorTurns, discard:feed.discardTurn,
    historical: feed.historical, ...options,
    endSession: async session => { retired.push(session); },
  });
  client.sync(true);
  const edit = text => { input.value = text; input.dispatchEvent(new InputEvent('input', {bubbles:true})); };
  const key = (options = {}) => input.dispatchEvent(new KeyboardEvent('keydown',
    {key:'Enter', bubbles:true, cancelable:true, ...options}));
  return {form, input, feed, client, calls, opens, retired, edit, key, send:$('agentSend'), reset:$('agentReset'),
    starter:document.querySelector('.starter-prompt'), chat:$('chat'), lens:$('brainLens'),
    ask: text => { edit(text); form.requestSubmit(); },
    finish: async (i, more = {}) => { calls[i].done({text:'答复', lang:'zh', ...more}); await Promise.resolve(); },
    error: async (i, code) => {
      const body = JSON.stringify({type:'error', code}) + '\n';
      await consumeAgentStream(new Response(body, {headers:{'Content-Type':'application/x-ndjson'}}),
        calls[i].frame).catch(calls[i].fail);
    }};
}
async function scenario(name, run, options) {
  try { await run(screen(options)); results.push({name}); }
  catch (e) { results.push({name, error:e.message}); }
}

await scenario('starters with focus, draft and IME', async f => {
  f.input.focus();
  check(!f.starter.disabled, 'focused field disabled starters');
  f.edit('尚未发出的草稿');
  check(!f.starter.disabled, 'draft disabled starters');
  f.input.dispatchEvent(new CompositionEvent('compositionstart'));
  check(!f.starter.disabled && f.send.disabled, 'IME must lock only draft submission');
  f.form.requestSubmit(); f.key({isComposing:true});
  check(!f.calls.length, 'sent a partial composition');
  f.starter.click();
  check(f.calls.length === 1 && f.calls[0].req.text === f.starter.textContent.trim(), 'wrong preset request');
  f.input.dispatchEvent(new CompositionEvent('compositionend'));
  await f.finish(0);
  check(f.input.value === '尚未发出的草稿' && !f.send.disabled, 'preset replaced or submitted the existing draft');
});

await scenario('thinking and streaming own the controls', async f => {
  f.ask('第一条');
  check(f.reset.disabled && f.send.disabled && !f.input.disabled, 'controls not locked before the first frame');
  f.calls[0].frame({type:'status', state:'working'});
  f.calls[0].frame({type:'delta', text:'半个回答'});
  f.edit('下一条草稿'); f.client.sync(true);
  check(f.send.disabled && f.reset.disabled && f.starter.disabled, 'render or new draft unlocked buttons');
  f.send.click(); f.form.requestSubmit(); f.key(); f.reset.click(); f.reset.dispatchEvent(new Event('click'));
  check(f.calls.length === 1 && !f.calls[0].signal.aborted && f.chat.innerText.includes('半个回答'), 'double send or reset during reply');
  await f.finish(0);
  check(!f.reset.disabled && !f.send.disabled && f.input.value === '下一条草稿' && f.calls.length === 1, 'completion queued or lost draft');
  f.key({shiftKey:true}); f.key({repeat:true}); check(f.calls.length === 1, 'modified Enter sent a message');
  f.key(); f.form.requestSubmit();
  check(f.calls.length === 2 && f.calls[1].req.text === '下一条草稿', 'explicit send not exactly once');
  await f.finish(1); f.reset.click();
  check(f.chat.childElementCount === 0 && f.retired.length === 1, 'idle refresh did not retire just this session');
});

await scenario('disconnect, reconnect and late frames', async f => {
  f.ask('断开前的提问'); f.calls[0].frame({type:'delta', text:'旧片段'});
  f.client.sync(false);
  check(f.calls[0].signal.aborted && !f.chat.childElementCount && f.input.disabled, 'interrupted turn stayed active');
  f.client.sync(true);
  check(f.input.value === '断开前的提问' && f.calls.length === 1 && !f.send.disabled, 'reconnect replayed or lost input');
  f.ask('新一轮'); f.edit('再下一条');
  f.calls[0].frame({type:'delta', text:'迟到片段'}); await f.finish(0, {text:'迟到回答', cell:{id:'123'}});
  check(!f.opens.length && !f.chat.innerText.includes('迟到') && f.chat.childElementCount === 1 &&
    f.calls.length === 2 && f.send.disabled && f.reset.disabled, 'old request mutated or unlocked the new turn');
  await f.finish(1); check(f.input.value === '再下一条' && !f.send.disabled, 'successor draft lost');
});

await scenario('overlapping narration and reply release independently', async f => {
  f.ask('第一题'); f.edit('下一题'); f.feed.beginTurn('narration', '前进', true);
  f.feed.appendNarration('narration', {time:1, text:'这段动作旁白还在逐字显示。'.repeat(8)});
  await f.finish(0);
  check(f.send.disabled && f.reset.disabled, 'chat completion unlocked a still-typing narration');
  f.form.requestSubmit(); f.reset.dispatchEvent(new Event('click'));
  check(f.calls.length === 1 && f.chat.childElementCount === 2, 'queued a submission or reset a live narration');
  f.feed.appendNarration('narration', {time:2, text:'完成。'}, true);
  check(!f.send.disabled && !f.reset.disabled && f.input.value === '下一题', 'finished narration kept the draft locked');
});

await scenario('failures preserve the newest edit', async f => {
  f.ask('可重试的问题'); await f.error(0, 'chat_busy');
  check(f.input.value === '可重试的问题' && !f.send.disabled && !f.reset.disabled && f.calls.length === 1, 'busy reply swallowed or replayed the question');
  check(document.body.textContent.includes('上一条'), 'busy was reported as a lost connection');
  f.form.requestSubmit(); f.edit('我刚写的'); await f.error(1, 'timeout');
  check(f.input.value === '我刚写的' && f.calls.length === 2, 'failure overwrote the newer draft');
  f.form.requestSubmit(); f.edit('不再提问'); f.edit(''); await f.error(2, 'timeout');
  check(f.input.value === '' && f.send.disabled, 'failure revived a deliberately deleted draft');
});

await scenario('expired context preserves unsent input', async f => {
  f.ask('之前的问题'); await f.finish(0); f.ask('追问'); f.edit('下一位的问题');
  await f.error(1, 'context_reset');
  check(f.input.value === '下一位的问题' && !f.chat.childElementCount && !f.reset.disabled && !f.send.disabled &&
    !f.retired.length && f.calls.length === 2, 'recovery deleted history, lost the draft or replayed');
  f.form.requestSubmit();
  check(f.calls[2].req.session !== f.calls[1].req.session && f.calls[2].req.round === null, 'new request inherited expired context');
});

const pageReads = [];
await scenario('disconnect cancels pending history pagination and ignores its late page', async f => {
  f.ask('第一问'); await f.finish(0, {history_seq:17});
  f.client.sync(false); f.client.sync(true);
  const row = {seq:17, turn:f.calls[0].req.turn, question:'第一问', reply:{text:'答复',lang:'zh'}};
  pageReads[0].done({items:[row],older:true,newer:false,present:true,expires_ms:180000});
  await Promise.resolve(); await Promise.resolve();
  f.chat.scrollTop = 0;
  const older = () => f.chat.dispatchEvent(new WheelEvent('wheel',{deltaY:-50}));
  older();
  check(pageReads[1]?.req.before===17,'older page was not requested');
  f.client.sync(false);
  check(pageReads[1].signal.aborted,'offline reader still owns a pending page');
  pageReads[1].done({items:[{...row,seq:16,turn:'b'.repeat(32),question:'stale page'}],older:true,newer:true});
  await Promise.resolve(); older(); await Promise.resolve();
  check(pageReads.length===2 && !f.chat.innerText.includes('stale page'),'stale page inserted or fetched again offline');
}, {history:(req,signal)=>new Promise(done=>pageReads.push({req,signal,done}))});

await scenario('late navigation and follow-up region', async f => {
  f.ask('看看左视叶'); f.lens.dataset.region = 'right'; f.lens.show();
  await Promise.resolve(); f.lens.close(); await Promise.resolve();
  await f.finish(0, {topic:'left', subject:'left', focus:'old-focus', cell:{id:'123'}});
  check(!f.opens.length, 'late answer reopened a window after manual navigation');
  f.ask('那这里呢');
  check(f.calls[1].req.view === 'right' && f.calls[1].req.topic === 'right' && !f.calls[1].req.focus, 'late answer overwrote the new region');
  f.edit('下一题'); f.edit('');
  await f.finish(1, {cell:{id:'456'}});
  check(!f.opens.length, 'an edited then cleared draft triggered late auto-navigation');
});

await scenario('action history cannot evict a streaming reply', async f => {
  f.ask('还在回答的问题');
  for (let i=0; i<12; i++) f.feed.beginTurn('action-'+i, '前进', true);
  f.calls[0].frame({type:'delta', text:'持续输出'});
  check(f.chat.innerText.includes('持续输出'), 'action feed evicted the live chat slot');
  await f.finish(0, {text:'完整回答'});
  check(f.chat.innerText.includes('完整回答') && f.chat.childElementCount === 8, 'completed answer disappeared or exceeded history cap');
});

await scenario('reading past three minutes preserves the conversation and draft', async f => {
  const clock = Date.now, schedule = window.setTimeout;
  let now = clock(), idleCallback;
  try {
    Date.now = () => now;
    window.setTimeout = (fn, ms, ...args) => {
      if (ms === 180000) idleCallback = fn;
      return schedule(fn, ms, ...args);
    };
    f.ask('左边为什么亮了'); await f.finish(0, {topic:'left'});
    f.edit('那右边'); now += 181000; idleCallback?.();
    f.input.dispatchEvent(new InputEvent('beforeinput', {inputType:'insertText', data:'呢', bubbles:true}));
    f.edit(f.input.value + '呢');
    check(f.input.value === '那右边呢' && f.chat.childElementCount === 1 && !f.retired.length,
      'reading or the next keystroke cleared the conversation');
    f.form.requestSubmit();
    check(f.calls[1].req.session === f.calls[0].req.session && f.calls[1].req.topic === 'left',
      'follow-up lost the original context');
    await f.finish(1);
    f.reset.click();
    check(!f.chat.childElementCount && f.retired.length === 1, 'explicit reset did not clear both turns');
  } finally { Date.now = clock; window.setTimeout = schedule; }
});

const result = document.createElement('script');
result.id='race-results'; result.type='application/json'; result.textContent=JSON.stringify(results);
document.body.replaceChildren(result);
