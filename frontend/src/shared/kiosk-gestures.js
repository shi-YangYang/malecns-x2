// Suppress browser chrome on exhibit content without consuming the pointers
// used by the atlas, multi-touch drive pad, or scrollable lists.
const editor = target => target?.closest?.('textarea, input, [contenteditable]:not([contenteditable="false"])');

export function mountKioskGestures(doc = document) {
  const guard = (type, shouldCancel) => doc.addEventListener(type, event => {
    if (shouldCancel(event)) event.preventDefault();
  }, { capture: true, passive: false });
  guard('contextmenu', () => true);
  for (const type of ['dragstart', 'selectstart', 'copy', 'cut']) {
    guard(type, e => !editor(e.target));
  }
  for (const type of ['dragover', 'drop']) {
    guard(type, e => !editor(e.target) || Array.from(e.dataTransfer?.types ?? []).includes('Files'));
  }
  guard('auxclick', e => e.button === 1 && !editor(e.target));
  guard('mousedown', e => e.button === 1 && !editor(e.target));
  guard('click', e => (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) && !!e.target?.closest?.('a[href]'));
}
