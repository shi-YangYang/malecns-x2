// Both shelves expose one tab stop. Selecting a category only browses the panel.
export function createCategoryRail(rail, panel, labels, idPrefix) {
  const tabs = labels.map((label, i) => {
    const tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'picker-option';
    tab.id = idPrefix + i;
    tab.textContent = label;
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', panel.id);
    return tab;
  });
  rail.replaceChildren(...tabs);

  function select(index) {
    if (!tabs[index]) return;
    tabs.forEach((tab, i) => {
      tab.tabIndex = i === index ? 0 : -1;
      tab.setAttribute('aria-selected', String(i === index));
    });
    rail.style.setProperty('--choice-index', index);
    panel.setAttribute('aria-labelledby', tabs[index].id);
  }
  function nextIndex(index, key) {
    const n = tabs.length;
    if (!tabs[index]) return;
    switch (key) {
      case 'Home': return 0;
      case 'End': return n - 1;
      case 'ArrowLeft': return (index + n - 1) % n;
      case 'ArrowRight': return (index + 1) % n;
    }
  }
  return { tabs, select, nextIndex };
}
