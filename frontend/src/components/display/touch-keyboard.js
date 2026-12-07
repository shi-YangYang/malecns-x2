// The venue uses Chrome on X11. A real text field can get focus there without
// ever opening the desktop keyboard. Keep fallback input inside this touch page.
import {getLocale, t} from '../../shared/locale.js';
import {candidates, loadPinyin} from './pinyin-decoder.js';

const rows = ['qwertyuiop','asdfghjkl','zxcvbnm'], numbers = ['1234567890','，。？！、：；','.@#%-+()'];
const el=(tag,cls)=>{const n=document.createElement(tag);n.className=cls;return n;};
export function bindTouchKeyboard(input, changed = () => {}) {
  const dialog=input.closest('dialog'), numeric=input.type==='password', events=new AbortController();
  const opts={signal:events.signal};
  // search inputs do not implement setRangeText in Chrome.
  if(input.type==='search')input.type='text';
  const panel=el('section','touch-keyboard');panel.id=input.id+'Keyboard';panel.hidden=true;
  panel.setAttribute('role','group');panel.setAttribute('aria-label',t('屏幕键盘'));
  const choices=el('div','touch-choices'), preedit=el('span','touch-preedit'), options=el('div','touch-options'), pages=el('div','touch-paging');
  preedit.setAttribute('aria-live','polite');options.setAttribute('data-verbatim','');
  const grid=el('div','touch-key-grid');
  choices.append(preedit,options,pages);panel.append(choices,grid);(dialog || document.body).append(panel);
  let mode='zh', buffer='', shift=false, symbols=false, bindings=[], index=0;
  const kiosk=/Linux/i.test(navigator.userAgent) && !/Android/i.test(navigator.userAgent);
  input.inputMode='none';
  input.setAttribute('virtualkeyboardpolicy','manual');
  if(kiosk)input.readOnly=true;
  function key(text,action,role='',label=null) {
    const b=el('button',role);b.type='button';b.textContent=text;
    if(label)b.setAttribute('aria-label',label);
    b.onclick=action;return b;
  }
  function replace(text,deleting=false) {
    let start=input.selectionStart,end=input.selectionEnd;
    if(deleting && start===end && start>0)start-=Array.from(input.value.slice(0,start)).at(-1).length;
    if(input.disabled || (input.maxLength>=0 && input.value.length-end+start+text.length>input.maxLength))return;
    input.setRangeText(text,start,end,'end');
    input.dispatchEvent(new Event('input',{bubbles:true}));
  }
  function select(i) {
    if(input.disabled || !bindings[i])return;
    const [word,length]=bindings[i];buffer=buffer.slice(length);replace(word);refresh();
  }
  function refresh() {
    index=0;bindings=candidates(buffer);paintChoices();changed();
  }
  function paintChoices() {
    preedit.textContent=buffer;preedit.title=buffer;options.replaceChildren();pages.replaceChildren();choices.hidden=!buffer;
    for(let i=index;i<Math.min(index+6,bindings.length);i++)
      options.append(key(bindings[i][0],()=>select(i),'touch-option'));
    if(bindings.length>6){
      pages.append(key('‹',()=>{index=Math.max(0,index-6);paintChoices();},'touch-nav',t('上一页')),
                     key('›',()=>{index=index+6<bindings.length?index+6:0;paintChoices();},'touch-nav',t('下一页')));
    }
    if(!bindings.length && buffer)options.append(key(buffer,()=>{const s=buffer;buffer='';replace(s);refresh();},'touch-option'));
  }
  function finishWord() {
    if(!buffer)return;
    // Pick the leading candidate for each remaining syllable, or keep literal text.
    let out='';
    while(buffer){const [word,n]=candidates(buffer)[0]??[buffer,buffer.length];out+=word;buffer=buffer.slice(n);}
    replace(out);refresh();
  }
  // The keyboard is a body-level overlay. Never resize the atlas, chat or composer.
  const composer=input.closest('.agent-composer') || input;
  function place() {
    if(panel.hidden)return;
    const rect=composer.getBoundingClientRect(), viewport=window.visualViewport;
    const left=viewport?.offsetLeft ?? 0, top=viewport?.offsetTop ?? 0;
    const width=viewport?.width ?? window.innerWidth, height=viewport?.height ?? window.innerHeight;
    const edge=Math.min(12,Math.round(width*.025)), sideRoom=rect.left-left-2*edge;
    // Wide kiosk: float beside the composer. Stacked layout: float just above it.
    const side=sideRoom>=420, size=Math.min(704,side?sideRoom:width-2*edge);
    const x=side?rect.left-edge-size:left+Math.max(edge,Math.min(rect.right-left-size,width-edge-size));
    const end=dialog||side?top+height-edge:Math.min(top+height-edge,rect.top-edge);
    panel.style.setProperty('--keyboard-x',x+'px');
    panel.style.setProperty('--keyboard-width',size+'px');
    panel.style.setProperty('--keyboard-bottom',(window.innerHeight-end)+'px');
    panel.style.setProperty('--keyboard-room',Math.max(0,end-top-edge)+'px');
  }
  const anchorResize=new ResizeObserver(place);
  function trackViewport(on) {
    const method=on?'addEventListener':'removeEventListener';
    window[method]('resize',place);
    window.visualViewport?.[method]('resize',place);
    window.visualViewport?.[method]('scroll',place);
    if(on)anchorResize.observe(composer);else anchorResize.disconnect();
  }
  function hide() {
    if(panel.hidden)return;
    buffer='';panel.hidden=true;trackViewport(false);
    refresh();
  }
  function press(ch) {
    if(input.disabled)return;
    if(!symbols && mode==='zh') {buffer+=ch;refresh();}
    else {finishWord();replace(ch);if(shift){shift=false;paint();}}
  }
  function paint() {
    panel.toggleAttribute('data-pinyin',!numeric && mode==='zh' && !symbols);
    grid.replaceChildren();
    if(numeric){
      for(const row of ['123','456','789']){
        const line=el('div','touch-key-row');grid.append(line);
        for(const ch of row)line.append(key(ch,()=>replace(ch)));
      }
      const line=el('div','touch-key-row');grid.append(line);
      line.append(key('⌫',()=>replace('',true)),key('0',()=>replace('0')),key(t('收起'),hide));
      return;
    }
    for(const row of (symbols?numbers:rows)){
      const line=el('div','touch-key-row');grid.append(line);
      for(const ch of row){const v=shift?ch.toUpperCase():ch;line.append(key(v,()=>press(v)));}
    }
    const actions=el('div','touch-key-row touch-actions');grid.append(actions);
    actions.append(key(mode==='zh'?'ABC':'拼音',()=>{finishWord();mode=mode==='zh'?'en':'zh';symbols=shift=false;paint();}),
      key(symbols?'ABC':'123',()=>{finishWord();symbols=!symbols;shift=false;paint();}));
    if(!symbols && mode==='zh')actions.append(key("'",()=>{if(buffer && !buffer.endsWith("'"))press("'");}));
    if(!symbols && mode==='en')actions.append(key('⇧',()=>{shift=!shift;paint();},'',t('大写')));
    actions.append(key(t('空格'),()=>{if(buffer)finishWord();else replace(' ');}),
      key('⌫',()=>{if(buffer){buffer=buffer.slice(0,-1);refresh();}else replace('',true);},'',t('退格')),
      key(t('收起'),()=>{finishWord();hide();},'touch-done'));
  }
  function open() {
    if(input.disabled || !panel.hidden)return;
    mode=getLocale()==='en'?'en':'zh';symbols=shift=false;
    input.inputMode='none';panel.hidden=false;trackViewport(true);place();
    input.focus({preventScroll:true});paint();refresh();
    if(numeric)return;
    panel.setAttribute('aria-busy','true');
    loadPinyin().then(()=>{if(!panel.hidden)refresh();},()=>{}).finally(()=>panel.removeAttribute('aria-busy'));
  }
  // Mark touch fields read-only BEFORE Chrome focuses them: GNOME must not open
  // a second keyboard. A real hardware keystroke restores normal editing.
  input.addEventListener('pointerdown',e=>{
    if(e.pointerType==='touch' || kiosk){input.readOnly=true;open();}
  },opts);
  input.addEventListener('click',e=>{if(kiosk && e.detail)open();},opts);
  panel.addEventListener('pointerdown',e=>{if(e.target.closest('button'))e.preventDefault();},opts);
  document.addEventListener('pointerdown',e=>{
    if(!panel.hidden && e.target!==input && !panel.contains(e.target))hide();
  },opts);
  input.addEventListener('keydown',e=>{
    if(!panel.hidden && e.key==='Escape'){e.preventDefault();e.stopPropagation();hide();return;}
    if(e.isTrusted && e.key!=='Process' && !e.isComposing){input.readOnly=false;if(!panel.hidden)hide();}
  },opts);
  dialog?.addEventListener('close',hide,opts);
  window.addEventListener('exhibit:language',()=>{if(!panel.hidden){finishWord();hide();}},opts);
  return {sync(blocked){if(blocked)hide();}, composing:()=>!!buffer,hide,
    destroy(){hide();events.abort();panel.remove();}};
}
