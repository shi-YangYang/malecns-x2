import { createCategoryRail } from './category-rail.js';
import { $ } from '../../shared/dom.js';
import { icon } from '../shared/icons.js';

export function bindPresetActions({ canPress, submit }) {
  const grid = $('presetActions'), dialog = $('danceDialog');
  if (!grid) return;
  let selected = null, session;
  function dismiss() {
    selected = null;
    dialog.close();
  }
  grid.addEventListener('click', (e) => {
    const button = e.target.closest('button[data-cue]');
    if (dialog.open || !canPress(button)) return;
    if (!button.hasAttribute('data-dance')) return submit(button.dataset.cue);
    selected = button;
    $('danceTitle').textContent = button.textContent;
    dialog.showModal();
  });
  dialog.querySelector('[data-cancel]').onclick = dismiss;
  dialog.querySelector('[data-close]').onclick = dismiss;
  dialog.addEventListener('cancel', dismiss);
  dialog.querySelector('[data-enable]').onclick = () => {
    if (!dialog.open) return;
    const button = selected;
    dismiss();
    if (canPress(button)) submit(button.dataset.cue);
  };
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && dialog.open) dismiss();
  });
  // A choice from a previous connection must not carry over to a new operator.
  return (nextSession) => {
    if (selected && (nextSession !== session || !canPress(selected))) dismiss();
    session = nextSession;
  };
}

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
  let tabsLife;
  function mountCategoryTabs(groups, filter) {
    const rail = $('presetOptions'), panel = $('presetActions');
    const entries = [['featured', '精选动作'], ...groups.map((g) => [g, g === '原厂舞蹈' ? '舞蹈' : g])];
    tabsLife?.abort();
    tabsLife = new AbortController();
    const events = { signal: tabsLife.signal };
    let selected = 0;
    const { tabs, select, nextIndex } = createCategoryRail(rail, panel, entries.map(([, label]) => label), 'preset-category-');
    function choose(i, focus = false) {
      if (!tabs[i]) return;
      if (selected !== i) {
        selected = i;
        rail.setAttribute('data-glide', '');
        select(i);
        filter(entries[i][0], true);
      }
      if (focus) tabs[i].focus({preventScroll: true});
      if (rail.scrollWidth > rail.clientWidth) tabs[i].scrollIntoView({block:'nearest',inline:'nearest'});
    }
    rail.removeAttribute('data-glide');
    select(0);
    rail.addEventListener('click', (e) => choose(tabs.indexOf(e.target.closest('[role="tab"]'))), events);
    rail.addEventListener('keydown', (e) => {
      if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      const j = nextIndex(tabs.indexOf(e.target), e.key);
      if (j === undefined) return;
      e.preventDefault();
      choose(j, true);
    }, events);
    filter(entries[0][0]);
  }
  let menuInstance = null;
  // The gesture picker keeps focus-only arrow navigation and single-click activation.
  function bindPresetNavigation(grid) {
    if (!grid) return;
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
    const entries = [...(state.catalog || []), ...(state.dance_menu || [])],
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
        if (a.group === '原厂舞蹈') {
          b.dataset.dance = '';
          b.setAttribute('aria-haspopup', 'dialog');
          b.setAttribute('aria-controls', 'danceDialog');
        }
        const glyph = base ? a.key : a.group === '原厂舞蹈' ? 'dance' : a.key === 'wave' ? 'wave' : signs[a.key.split('_')[1]] || 'smile';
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
      mountCategoryTabs(groups, (group, changed = false) => {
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
