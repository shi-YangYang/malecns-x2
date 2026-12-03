// Localize exhibit chrome only. Never replace controls, input values, visitor messages
// or model output: those nodes may own pointer capture, IME state or a live stream.
import { english } from './locale-copy.js';

const key = 'malecns.exhibit.language';
let selected = 'zh';
export const getLocale = () => selected;
export const t = value => selected === 'en' ? english(value) : value;

export function mountLocale({wall=false}={}) {
  const root = document.documentElement;
  const toggle = document.querySelector('[data-locale-toggle]');
  const words = new WeakMap(), attributes = new WeakMap();
  const names = ['aria-label','aria-description','alt','title','placeholder'];
  const skip = 'svg,script,style,template,textarea:not([placeholder]),[data-verbatim],.chat-ink,.chat-verbatim,[data-locale-toggle]';
  function localized(value, record) {
    const source = record?.shown === value ? record.source : value;
    const shown = t(source);
    return {source, shown};
  }
  function applyText(node) {
    if (!node.data.trim() || node.parentElement?.closest(skip)) return;
    const r = localized(node.data, words.get(node));
    if (r.source !== r.shown || words.has(node)) words.set(node, r);
    if (r.shown !== node.data) node.data = r.shown;
  }
  function applyAttr(el, attr) {
    if (!el.hasAttribute(attr) || el.matches(skip)) return;
    const store = attributes.get(el) || {};
    const value = el.getAttribute(attr), r = localized(value, store[attr]);
    if (value !== r.shown || store[attr]) {store[attr] = r; attributes.set(el, store);}
    if (value !== r.shown) el.setAttribute(attr, r.shown);
  }
  function scan(node) {
    if (node.nodeType === Node.TEXT_NODE) {applyText(node); return;}
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches(skip)) return;
    names.forEach(name => applyAttr(node,name));
    for (const child of node.childNodes) scan(child);
  }
  function paint() {
    root.lang = selected === 'en' ? 'en' : 'zh-CN';
    toggle.textContent = selected === 'en' ? '中文' : 'EN';
    toggle.lang = selected === 'en' ? 'zh-CN' : 'en';
    toggle.setAttribute('aria-label', selected === 'en' ? '切换到中文' : 'Switch to English');
    toggle.title = toggle.getAttribute('aria-label');
    scan(document.head.querySelector('title')); scan(document.body);
    window.dispatchEvent(new Event('exhibit:language'));
  }
  let animations = [];
  const captions = '.atlas-pin span,.key-face>span,.picker-option,.voice-head h2,.welcome-intro h3,.scene-caption>span,.bank-switch button';
  function change(next) {
    if (next === selected) return;
    selected = next;
    // A moving scan line reveals the new copy. No frozen screenshots or overlays
    // that could swallow a pointer-up on a held direction key.
    const sweep = document.querySelector('.locale-sweep');
    animations.forEach(a => a.cancel()); animations = [];
    paint();
    if (sweep && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      // The text comes into focus in the same direction as the light. Animate
      // only captions, never canvases, video or the controls' hit areas.
      for (const el of document.querySelectorAll(captions)) {
        const {left,width} = el.getBoundingClientRect();
        if (width) animations.push(el.animate([
          {opacity:0,clipPath:'inset(0 100% 0 0)'},{opacity:1,clipPath:'inset(0 0 0 0)'}
        ],{delay:Math.max(0,left/innerWidth)*250,duration:210,fill:'backwards',easing:'ease-out'}));
      }
      animations.push(sweep.animate([{transform:'translateX(-101%)',opacity:0},
        {opacity:.9,offset:.22},{opacity:.75,offset:.7},
        {transform:'translateX(101%)',opacity:0}],{duration:530,easing:'cubic-bezier(.24,.55,.35,1)'}));
    }
  }
  try { if (localStorage.getItem(key) === 'en') selected = 'en'; } catch {}
  const sweep = document.createElement('div');
  sweep.className='locale-sweep'; sweep.setAttribute('aria-hidden','true');document.body.append(sweep);
  paint();
  toggle.addEventListener('click', () => {
    const next = selected === 'en' ? 'zh' : 'en';
    try {localStorage.setItem(key,next);} catch {}
    change(next);
  });
  window.addEventListener('storage', e => {
    if (!wall && (e.key === key || e.key === null)) change(e.newValue === 'en' ? 'en' : 'zh');
  });
  new MutationObserver(records => {
    if (selected !== 'en') return;
    for (const r of records) {
      if (r.type === 'attributes') applyAttr(r.target,r.attributeName);
      else if (r.type === 'characterData') applyText(r.target);
      else if (!r.target.closest?.(skip)) for (const n of r.addedNodes) scan(n);
    }
  }).observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:names});
  return change;
}
