// A native overlay owns the keyboard. The web editor stays in its grid slot.
export function bindTouchKeyboard(input) {
  let composing = false;
  input.addEventListener('compositionstart', () => {composing = true;});
  input.addEventListener('compositionend', () => {composing = false;});
  input.addEventListener('blur', () => {composing = false;});
  input.addEventListener('pointerdown', event => {
    // Hide on GNOME can leave the caret focused. Reopen on a tap without
    // changing the draft, selection, or the position of the control being hit.
    if (event.isPrimary && event.pointerType === 'touch' && document.activeElement === input &&
        !composing && input.selectionStart === input.selectionEnd) {
      input.blur(); input.focus({preventScroll:true});
    }
  });
}
