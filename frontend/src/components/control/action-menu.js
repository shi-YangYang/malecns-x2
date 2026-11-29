import { $, text } from '../../shared/dom.js';
import { icon } from '../shared/icons.js';

export function createActionMenu() {
  const label = {},
    kind = {};
  const featured = [
    'wave',
    'preset_1007_3',
    'preset_3017_11',
    'preset_1003_2',
    'preset_1013_2',
    'preset_3001_11',
  ];
  const signs = {
    1001: 'wave',
    1002: 'wave',
    1003: 'handshake',
    1004: 'heart',
    1007: 'heart',
    1008: 'wave',
    1010: 'spark',
    1011: 'wave',
    1013: 'salute',
    3001: 'bow',
    3008: 'heart',
    3017: 'clap',
    3031: 'wave',
  };
  let pickerLife;
  function mountPresetPicker(groups, filter) {
    const trigger = $('presetGroup'),
      list = $('presetOptions'),
      root = trigger.parentElement;
    const entries = [['featured', '精选动作'], ...groups.map((g) => [g, g])];
    // One list and one selection, whether it is an inline arcade selector or a popup.
    pickerLife?.abort();
    pickerLife = new AbortController();
    const events = { signal: pickerLife.signal },
      wide = matchMedia('(min-width:1280px)');
    let selected = 0,
      inline;
    const options = entries.map(([, name], i) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'picker-option';
      b.setAttribute('role', 'option');
      b.setAttribute('aria-selected', String(i === selected));
      b.append(document.createTextNode(name), icon('check'));
      return b;
    });
    list.replaceChildren(...options);
    trigger.disabled = !groups.length;
    function tabStop(i) {
      options.forEach((b, j) => {
        b.tabIndex = inline && j === i ? 0 : -1;
      });
    }
    function layout() {
      const next = wide.matches && entries.length > 1 && entries.length <= 4;
      if (next === inline) return;
      const hadFocus = root.contains(document.activeElement);
      inline = next;
      root.toggleAttribute('data-inline', inline);
      root.classList.remove('opens-up');
      // Enter the new layout at the committed selection, without sliding across axes.
      list.removeAttribute('data-glide');
      list.style.setProperty('--choice-index', selected);
      trigger.hidden = inline;
      list.hidden = list.inert = !inline;
      list.style.removeProperty('max-height');
      trigger.setAttribute('aria-expanded', 'false');
      list.setAttribute('aria-orientation', inline ? 'horizontal' : 'vertical');
      tabStop(selected);
      if (hadFocus) (inline ? options[selected] : trigger).focus({ preventScroll: true });
    }
    function place() {
      if (inline || list.hidden) return;
      const r = trigger.getBoundingClientRect(),
        p = root.closest('.pad').getBoundingClientRect();
      const below = Math.min(innerHeight, p.bottom) - r.bottom - 12,
        above = r.top - Math.max(0, p.top) - 12;
      const up = below < list.scrollHeight + 2 && above > below;
      root.classList.toggle('opens-up', up);
      list.style.maxHeight = Math.max(0, up ? above : below) + 'px';
    }
    function open() {
      if (inline) return;
      list.removeAttribute('data-glide');
      list.hidden = list.inert = false;
      trigger.setAttribute('aria-expanded', 'true');
      place();
      options[selected].focus({ preventScroll: true });
      options[selected].scrollIntoView({ block: 'nearest' });
    }
    function close(restore = false) {
      if (inline || list.hidden) return;
      trigger.setAttribute('aria-expanded', 'false');
      if (restore) trigger.focus({ preventScroll: true });
      list.hidden = list.inert = true;
    }
    function choose(i) {
      if (i < 0 || list.inert) return;
      if (i === selected) {
        tabStop(i);
        close(true);
        return;
      }
      options[selected].setAttribute('aria-selected', 'false');
      selected = i;
      options[i].setAttribute('aria-selected', 'true');
      tabStop(i);
      list.setAttribute('data-glide', '');
      list.style.setProperty('--choice-index', i);
      const [key, name] = entries[i];
      text('groupName', name);
      trigger.setAttribute('aria-label', '选择动作分类：' + name);
      filter(key, true);
      close(true);
    }
    trigger.addEventListener('click', () => (list.hidden ? open() : close(true)), events);
    trigger.addEventListener(
      'keydown',
      (e) => {
        if (['ArrowDown', 'ArrowUp'].includes(e.key)) {
          e.preventDefault();
          open();
        }
      },
      events,
    );
    list.addEventListener(
      'keydown',
      (e) => {
        const i = options.indexOf(document.activeElement),
          n = options.length;
        if (i < 0) return;
        if (!inline && e.key === 'Escape') {
          e.preventDefault();
          close(true);
          return;
        }
        if (e.key === 'Tab') {
          if (!inline) close(true);
          return;
        }
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          choose(i);
          return;
        }
        const next = {
          Home: 0,
          End: n - 1,
          [inline ? 'ArrowRight' : 'ArrowDown']: (i + 1) % n,
          [inline ? 'ArrowLeft' : 'ArrowUp']: (i + n - 1) % n,
        }[e.key];
        if (next !== undefined) {
          e.preventDefault();
          tabStop(next);
          options[next].focus({ preventScroll: inline });
        }
      },
      events,
    );
    list.addEventListener(
      'click',
      (e) => choose(options.indexOf(e.target.closest('[role="option"]'))),
      events,
    );
    document.addEventListener(
      'pointerdown',
      (e) => {
        if (!root.contains(e.target)) close();
      },
      events,
    );
    root.addEventListener(
      'focusout',
      (e) => {
        if (!root.contains(e.relatedTarget)) {
          close();
          tabStop(selected);
        }
      },
      events,
    );
    wide.addEventListener('change', layout, events);
    window.addEventListener('resize', place, events);
    layout();
    filter(entries[selected][0]);
  }
  let menuInstance = null;
  // The gesture picker keeps focus-only arrow navigation and single-click activation.
  function bindPresetNavigation(grid) {
    if (!grid) return;
    grid.setAttribute('role', 'group');
    grid.setAttribute('aria-description', '方向键选择，回车或空格执行。');
    grid.addEventListener('keydown', (e) => {
      const directions = {
        ArrowUp: 'forward',
        ArrowDown: 'backward',
        ArrowLeft: 'left',
        ArrowRight: 'right',
      };
      const from = e.target.closest?.('button[data-cue]'),
        dir = directions[e.key];
      if (!dir || !from || from.disabled || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      if (from.getAttribute('aria-disabled') === 'true') return;
      const keys = [
        ...grid.querySelectorAll('button[data-cue]:not([hidden]):enabled:not([aria-disabled="true"])'),
      ];
      let next;
      // Use actual key positions, including the scroll offset and responsive column count.
      const h = dir === 'left' || dir === 'right',
        sign = dir === 'forward' || dir === 'left' ? -1 : 1;
      const r = from.getBoundingClientRect(),
        cx = r.left + r.width / 2,
        cy = r.top + r.height / 2;
      let nearest = Infinity;
      for (const b of keys) {
        if (b === from) continue;
        const t = b.getBoundingClientRect(),
          dx = t.left + t.width / 2 - cx,
          dy = t.top + t.height / 2 - cy;
        const along = sign * (h ? dx : dy),
          across = Math.abs(h ? dy : dx);
        if (along > 1 && across < (h ? r.height + t.height : r.width + t.width) / 2 - 1 && along < nearest) {
          nearest = along;
          next = b;
        }
      }
      next?.focus();
    });
  }
  bindPresetNavigation($('presetActions'));
  function sync(state) {
    if (menuInstance === state.instance) return;
    const entries = state.catalog || [],
      groups = [...new Set(entries.map((a) => a.group).filter((g) => g !== '基础动作'))];
    for (const a of entries) {
      label[a.key] = a.label;
      kind[a.key] = a.group;
    }
    if ($('baseActions')) {
      const grid = $('presetActions');
      function button(a, base) {
        const b = document.createElement('button');
        b.type = 'button';
        b.id = a.key;
        b.dataset.cue = a.key;
        b.disabled = true;
        b.className = 'arcade-key ' + (base ? 'base-choice' : 'preset-choice');
        const glyph = base ? a.key : a.key === 'wave' ? 'wave' : signs[a.key.split('_')[1]] || 'smile';
        const caption = document.createElement('span');
        caption.textContent = a.label;
        const face = document.createElement('span');
        face.className = 'key-face';
        face.append(icon(glyph), caption);
        b.append(face);
        return b;
      }
      $('baseActions').replaceChildren(
        ...entries.filter((a) => a.group === '基础动作').map((a) => button(a, true)),
      );
      const presets = entries.filter((a) => a.group !== '基础动作'),
        buttons = new Map(presets.map((a) => [a.key, button(a, false)]));
      mountPresetPicker(groups, (group, changed = false) => {
        grid.toggleAttribute('data-reveal', changed);
        const all =
          group === 'featured'
            ? [...featured, ...presets.map((p) => p.key).filter((k) => !featured.includes(k))]
            : presets.map((p) => p.key);
        for (const k of all) {
          const b = buttons.get(k);
          if (!b) continue;
          b.hidden = group === 'featured' ? !featured.includes(k) : kind[k] !== group;
          grid.append(b);
        }
        grid.scrollTop = 0;
      });
    }
    menuInstance = state.instance;
  }
  return { sync, label, kind };
}
