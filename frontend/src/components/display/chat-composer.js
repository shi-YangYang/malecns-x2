import { bindTouchKeyboard } from './touch-keyboard.js';
import { bindChatVoice } from './chat-voice.js';
import { drawStarterPair } from '../../shared/starter-prompts.js';
import { $ } from '../../shared/dom.js';

export function bindChatComposer(form, {state, ask, voiceRequest, voiceTurns}) {
  const input = $('agentPrompt'), send = $('agentSend'), reset = $('agentReset');
  const welcome = $('chatWelcome'), starters = [...welcome.querySelectorAll('.starter-prompt')];
  function refreshStarters() {
    const pair = drawStarterPair();
    starters.forEach((button, i) => {
      button.querySelector('use').setAttribute('href', '#fx-' + pair[i].icon);
      button.querySelector('span').textContent = pair[i].text;
      button.hidden = false;
    });
  }
  refreshStarters();
  let composing = false, edits = 0;
  const mic = bindChatVoice($('agentVoice'),voiceRequest,sync,voiceTurns);
  const keyboard = bindTouchKeyboard(input, sync);
  function sync() {
    const {online, busy} = state();
    mic?.sync(online, busy);
    const blocked = busy || !!mic?.locksText();
    if (!online || blocked) composing = false;
    input.disabled = !online || blocked;
    keyboard.sync(input.disabled);
    send.disabled = input.disabled || composing || keyboard.composing() || !input.value.trim();
    reset.disabled = blocked; // An idle visitor can clear the conversation even offline.
    for (const button of starters) button.disabled = input.disabled;
    form.setAttribute('aria-busy', String(blocked));
  }
  function setDraft(text) {
    input.value = text;
    sync();
  }
  form.addEventListener('submit', e => {
    e.preventDefault();
    if (!input.disabled && !send.disabled && !composing) void ask();
  });
  for (const button of starters) {
    button.addEventListener('click', e => {
      if (button.disabled || welcome.hidden) return;
      if (!e.detail) input.focus({preventScroll:true});
      // A preset submits its own text; it never takes over the visitor's draft or IME.
      void ask(button.textContent.trim());
    });
  }
  input.addEventListener('input', () => { edits++; sync(); });
  input.parentElement.addEventListener('click', e => {
    if (e.target === e.currentTarget && !input.disabled) input.focus();
  });
  input.addEventListener('compositionstart', () => { edits++; composing = true; sync(); });
  input.addEventListener('compositionend', () => { composing = false; sync(); });
  input.addEventListener('keydown', e => {
    if (e.key !== 'Enter' || e.shiftKey || e.isComposing || composing || e.keyCode === 229) return;
    e.preventDefault();
    if (!e.repeat && !send.disabled) form.requestSubmit(send);
  });
  return {sync, setDraft, checkPlayback: queued => mic?.checkPlayback(queued), stopVoice() { mic?.stop(); }, clear() { composing = false; setDraft(''); refreshStarters(); },
    draft: () => input.value, revision: () => edits};
}
