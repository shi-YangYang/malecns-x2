import { t } from '../../shared/locale.js';
// One non-modal outlet per screen. Showing a message never moves keyboard focus.
import { icon } from './icons.js';

const variants = {
  error: { icon: 'notice', label: '错误', duration: 7000 },
  info: { icon: 'info', label: '提示', duration: 5000 },
  success: { icon: 'check', label: '完成', duration: 4000 },
};
const MAX_VISIBLE = 3;
let center;

function createCenter() {
  const active = new Map();
  const layer = document.createElement('div');
  layer.className = 'message-layer';
  const stack = document.createElement('div');
  stack.className = 'message-stack';
  stack.hidden = true;
  if (typeof stack.showPopover === 'function') stack.popover = 'manual';
  const live = (role) => {
    const region = document.createElement('span');
    region.className = 'message-sr';
    region.setAttribute('role', role);
    region.setAttribute('aria-atomic', 'true');
    layer.append(region);
    return region;
  };
  const urgent = live('alert'),
    polite = live('status');
  layer.append(stack);

  // A modal makes the rest of the document inert. Keep the outlet inside the
  // top dialog's accessibility tree, but outside its clipping/scroll area.
  const dialogs = [...document.querySelectorAll('dialog')];
  const opened = dialogs.filter((dialog) => dialog.open);
  function place() {
    const parent = opened.at(-1) ?? document.body;
    if (layer.parentNode !== parent) parent.append(layer);
    const visible = stack.childElementCount > 0;
    stack.hidden = !visible;
    if (!stack.popover) return;
    if (visible && !stack.matches(':popover-open')) stack.showPopover();
    else if (!visible && stack.matches(':popover-open')) stack.hidePopover();
  }
  const observer = new MutationObserver((records) => {
    for (const { target } of records) {
      const i = opened.indexOf(target);
      if (i >= 0) opened.splice(i, 1);
      if (target.open) opened.push(target);
    }
    place();
  });
  for (const dialog of dialogs) observer.observe(dialog, { attributes: true, attributeFilter: ['open'] });
  place();

  function dismiss(key) {
    const entry = active.get(key);
    if (!entry) return;
    clearTimeout(entry.timer);
    active.delete(key);
    entry.card.remove();
    if (entry.region.textContent === entry.announcement || entry.region.textContent === t(entry.announcement)) entry.region.textContent = '';
    place();
  }

  function show(type, text, { key = text, duration = variants[type].duration, lang = document.documentElement.lang || 'zh-CN' } = {}) {
    if (typeof text !== 'string' || !text.trim()) return;
    const existing = active.get(key);
    if (existing?.text === text && existing.type === type) return;
    if (existing) dismiss(key);
    if (active.size >= MAX_VISIBLE) {
      const oldest = [...active.values()].find((entry) => !entry.sticky) ?? active.values().next().value;
      dismiss(oldest.key);
    }

    const card = document.createElement('div'),
      copy = document.createElement('span');
    card.className = 'exhibit-message';
    card.dataset.type = type;
    copy.className = 'message-copy';
    copy.lang = lang;
    copy.textContent = text;
    const glyph = icon(variants[type].icon);
    glyph.classList.add('message-icon');
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'secondary outline message-close';
    close.setAttribute('aria-label', '关闭提示');
    close.append(icon('close'));
    close.addEventListener('click', () => dismiss(key));
    card.append(glyph, copy, close);
    const region = type === 'error' ? urgent : polite;
    const announcement = lang === 'en' ? text : variants[type].label + '：' + text;
    const entry = { key, type, text, card, region, announcement, sticky: duration === 0, timer: 0 };
    active.set(key, entry);
    stack.append(card);
    place();
    region.lang = lang;
    region.textContent = announcement;

    if (!entry.sticky) {
      let remaining = duration,
        started,
        hovered = false;
      function syncTimer() {
        if (entry.timer) {
          clearTimeout(entry.timer);
          remaining = Math.max(0, remaining - (performance.now() - started));
          entry.timer = 0;
        }
        if (hovered || card.contains(document.activeElement)) return;
        started = performance.now();
        entry.timer = setTimeout(() => dismiss(key), remaining);
      }
      card.addEventListener('pointerenter', (e) => {
        hovered = e.pointerType !== 'touch';
        syncTimer();
      });
      card.addEventListener('pointerleave', () => {
        hovered = false;
        syncTimer();
      });
      card.addEventListener('focusin', syncTimer);
      card.addEventListener('focusout', () =>
        queueMicrotask(() => {
          if (active.get(key) === entry) syncTimer();
        }),
      );
      syncTimer();
    }
  }

  function destroy() {
    observer.disconnect();
    for (const entry of active.values()) clearTimeout(entry.timer);
    active.clear();
    layer.remove();
  }
  return { show, dismiss, destroy };
}

const outlet = () => (center ??= createCenter());
export const message = {
  mount: outlet,
  error: (text, options) => outlet().show('error', text, options),
  info: (text, options) => outlet().show('info', text, options),
  success: (text, options) => outlet().show('success', text, options),
  dismiss: (key) => center?.dismiss(key),
  destroy() {
    center?.destroy();
    center = undefined;
  },
};
