// The history entry outlives a reload, not a new visitor. No transcript/draft goes into browser storage.
export function tabContext() {
  // Carry only the existing chat handle through an explicit trip to the robot controls.
  const key='pip.touch.navigation';
  let carry=null;
  try{carry=JSON.parse(sessionStorage.getItem(key));sessionStorage.removeItem(key);}catch{}
  const saved = window.history.state?.pipContext ?? carry;
  let value = saved && /^[0-9a-f]{32}$/.test(saved.id) ? saved : {};
  document.querySelector('a.screen-nav[href="/control"]')?.addEventListener('click',()=>{
    try{sessionStorage.setItem(key,JSON.stringify(value));}catch{}
  });
  return {
    read: () => value,
    save(next) {
      value = next;
      try { window.history.replaceState({...window.history.state, pipContext:next}, ''); } catch { /* ephemeral tab */ }
    },
  };
}

// Only three pages of settled chat have DOM nodes. Loading in either direction evicts from the opposite end.
const MAX_ROWS = 48, EDGE = 100;
export function historyWindow({box, load, insert, discard, onError, available = () => true}) {
  const rows = new Map();
  let older = false, newer = false, request = null, lastTop = 0, fingerY = 0;
  const keys = () => [...rows.keys()].sort((a,b) => a-b);
  const nearEnd = () => box.scrollHeight - box.clientHeight - box.scrollTop <= EDGE;
  function anchor() {
    const top = box.getBoundingClientRect().top;
    const node = [...box.children].find(n => n.getBoundingClientRect().bottom > top);
    return node && {node, y:node.getBoundingClientRect().top};
  }
  function place(mark) {
    if (mark?.node.isConnected) box.scrollTop += mark.node.getBoundingClientRect().top - mark.y;
    lastTop = box.scrollTop;
  }
  function add(row) {
    if (rows.has(row.seq)) return;
    const order = keys(), next = order.find(n => n > row.seq);
    const before = next ? rows.get(next) : order.length ? rows.get(order.at(-1)).nextElementSibling : box.firstElementChild;
    const node = insert(row, before);
    node.dataset.historySeq = row.seq;
    rows.set(row.seq, node);
  }
  function drop(n) {
    discard(rows.get(n).dataset.requestId); rows.delete(n);
  }
  function trim(fromTop) {
    const order = keys();
    while (order.length > MAX_ROWS) {
      drop(fromTop ? order.shift() : order.pop());
      if (fromTop) older = true; else newer = true;
    }
  }
  function stop() { request?.abort(); request = null; }
  function clear() { stop(); for (const key of rows.keys()) drop(key); older = newer = false; lastTop = box.scrollTop; }
  function latest(page) {
    const old = keys(), last = old.at(-1);
    if (old.length && (newer || !nearEnd())) {
      if (page.items.at(-1)?.seq > last) newer = true;
      return; // Reconnecting while reading is not an instruction to jump to the end.
    }
    if (old.length && (!page.items.length || page.items[0].seq > last+1)) clear();
    if (!rows.size || page.items[0]?.seq <= old[0]) older = page.older;
    for (const row of page.items) add(row);
    newer = page.newer; trim(true); box.scrollTop = box.scrollHeight; lastTop = box.scrollTop;
  }
  function commit(seq, node) {
    if (!Number.isSafeInteger(seq)) return;
    const mark = anchor();
    if (newer || (rows.size >= MAX_ROWS && !nearEnd())) {
      discard(node.dataset.requestId); newer = true;
    } else {
      node.dataset.historySeq = seq; rows.set(seq, node); trim(true);
    }
    place(mark);
  }
  async function more(up) {
    if (!available() || request || !(up ? older && box.scrollTop <= EDGE : newer && nearEnd())) return;
    const order = keys();
    if (!order.length) return;
    const owner = request = new AbortController();
    try {
      const page = await load(up ? {before:order[0]} : {after:order.at(-1)}, owner.signal);
      if (request !== owner) return;
      const mark = anchor();
      if (up) older = page.older; else newer = page.newer;
      for (const row of page.items) add(row);
      trim(!up); place(mark);
    } catch (e) {
      if (request === owner && !owner.signal.aborted) onError(e);
    } finally { if (request === owner) request = null; }
  }
  box.addEventListener('scroll', () => {
    const y=box.scrollTop, delta=y-lastTop; lastTop=y;
    if (delta) void more(delta < 0);
  }, {passive:true});
  box.addEventListener('wheel', e => { if (e.deltaY) void more(e.deltaY < 0); }, {passive:true});
  box.addEventListener('touchstart', e => { fingerY=e.touches[0].clientY; }, {passive:true});
  box.addEventListener('touchmove', e => {
    const y=e.touches[0].clientY; if (Math.abs(y-fingerY)>8) { void more(y>fingerY); fingerY=y; }
  }, {passive:true});
  box.addEventListener('keydown', e => {
    if (['Home','PageUp','ArrowUp'].includes(e.key)) void more(true);
    if (['End','PageDown','ArrowDown'].includes(e.key)) void more(false);
  });
  return {latest, commit, clear, stop};
}
