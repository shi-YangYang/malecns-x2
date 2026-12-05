// The history entry outlives a reload, not a new visitor. No transcript/draft goes into browser storage.
export function useTabContext() {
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
