const NS = 'http://www.w3.org/2000/svg';
// A single, offline set of line symbols for the two Pico screens. Labels carry the meaning.
const drawings = {
  fly: 'M10 7c-2-5-8-5-7 0 1 3 5 5 8 6m3-6c2-5 8-5 7 0-1 3-5 5-8 6M9 11c-4 1-6 4-5 6 2 2 5 0 7-3m4-3c4 1 6 4 5 6-2 2-5 0-7-3M10 8a2 2 0 1 1 4 0c0 1-1 2-2 2s-2-1-2-2zm2 2c-3 1-2 8 0 10 2-2 3-9 0-10zm-1-5L9 3m4 2 2-2',
  dance: 'M8 17V6l12-3v11M8 9l12-3M8 17a3 2.5 0 1 1-6 0 3 2.5 0 1 1 6 0m12-3a3 2.5 0 1 1-6 0 3 2.5 0 1 1 6 0',
  power: 'M12 3v9m-5-7a8.5 8.5 0 1 0 10 0',
  chevron: 'm6 9 6 6 6-6',
  check: 'm5 12 4 4L19 6',
  close: 'm6 6 12 12M18 6 6 18',
  notice: 'm12 3 10 18H2L12 3zM12 9v5m0 3v.1',
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 11v6m0-10v.1',
  forward: 'M12 20V4m-7 7 7-7 7 7',
  left: 'M19 20v-6a6 6 0 0 0-6-6H4m5-5L4 8l5 5',
  right: 'M5 20v-6a6 6 0 0 1 6-6h9m-5-5 5 5-5 5',
  backward: 'M12 4v16m-7-7 7 7 7-7',
  stop: 'M6 6h12v12H6z',
  play: 'm8 4 12 8-12 8z',
  pulse: 'M2 12h5l3-7 4 15 3-8h5',
  rotate: 'M20 8c-2-2-5-3-8-3C6 5 2 8 2 12s4 7 10 7 10-3 10-7m-2-8v4h-4',
  robot:
    'M5 8a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM9 10v2m6-2v2m-5 4h4M2 10v4m20-4v4M12 2v3',
  wave: 'M8.4 12.4 5.7 8c-.8-1.3.9-2.4 1.8-1.3l3 3.9L8.4 5.4c-.6-1.5 1.2-2.2 1.9-.8l2.2 4.5-1.1-5.2c-.3-1.4 1.7-1.9 2.1-.3l1.3 5 .2-4.1c.1-1.4 2-1.4 2 .1l.2 6.8 1.2-1.8c.9-1.4 2.7-.2 2 1.3l-2.7 5.6c-1.8 4-6.8 5.5-9.6 2.7l-5.3-5.4c-1.1-1.2.5-2.8 1.8-1.8l3.4 2.6M2.4 7.2l1.1 2.2m15-7 1.6 2.1',
  heart: 'M12 20.2 4.1 12.5C-.3 7.9 5.1 2.3 9.6 5.8L12 8l2.4-2.2c4.5-3.5 9.9 2.1 5.5 6.7z',
  spark: 'm12 2 2.6 7.4L22 12l-7.4 2.6L12 22l-2.6-7.4L2 12l7.4-2.6z',
  handshake:
    'm2.2 12.3 3.6-6.8 3.4 1.1m12.6 5.7-3.5-6.8-3 .8m-8.9 9.1-1.8-1.7m4.2-6.5 3.7-1.2c1.5-.5 2.3.3 3.3 1.2l3.7 4.2m-10-3.5-3.4 4c-.9 1.3.9 2.6 2.1 1.5l2.3-2.1 5.4 3.4c1.3.9.3 2.8-1.1 2.1l-3.6-2.1m2.4 4.3-3.8-2.2m1.7 3.6-3.9-2.3',
  clap: 'm3.6 14.5 3.8-5c.8-1.1 2.1-.2 1.5.9l-1.2 2.4 4.4-5.7c.8-1 2.2.1 1.4 1.2l-3.2 4.8 4.5-5c.9-1 2.1.2 1.3 1.3l-3.8 4.8 3.9-3.7c1-1 2.2.3 1.3 1.4l-5.1 6.3c-2.3 2.7-5 2.7-7.1.8l-1.7-1.4c-.9-.8-.8-2 .0-3.1zm12.7 5.3c1-.3 1.9-1 2.5-2l2-3.9m-5.9-9.8.6-2.1m2.3 3.4 2.1-1.2',
  salute:
    'M13 10.4V8.8m-3.4 3.4a3.6 3.6 0 0 0 6.8-.9V8.8m-5.1-.6 4.2-1.3 3.2.5m-6.2-1.7 3.1-.8 2.6.5M3.6 13.7l5.3-6.2 3.9-1.8m-9.2 8 1.5 2c.7.9 1.5 1 2.3.1l3.1-3.1m-4.2 9V19m10.2-5.2 2.6 2.2c1.1.9 1.6 2.1 1.6 4.6',
  bow: 'M17.7 10.4a2.1 2.1 0 1 0 4.2 0 2.1 2.1 0 1 0-4.2 0zM16.9 9.6l-5.1-3.1c-1.4-.8-2.6-.4-3.1.9L6.4 13l1.9 8m-1.9-8-2.6 7.8m7.6-11.6 1.8 4.6 4.2 2',
  smile: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0zM8.5 9.5h.1m6.8 0h.1M8 14q4 5 8 0',
};
export function mountIcons() {
  const sprite = document.createElementNS(NS, 'svg');
  sprite.classList.add('symbols');
  sprite.setAttribute('aria-hidden', 'true');
  for (const [name, path] of Object.entries(drawings)) {
    const sym = document.createElementNS(NS, 'symbol'),
      p = document.createElementNS(NS, 'path');
    sym.id = 'fx-' + name;
    sym.setAttribute('viewBox', '0 0 24 24');
    p.setAttribute('d', path);
    sym.append(p);
    sprite.append(sym);
  }
  document.body.prepend(sprite);
}

export function icon(key) {
  const svg = document.createElementNS(NS, 'svg'),
    use = document.createElementNS(NS, 'use');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '#fx-' + key);
  svg.append(use);
  return svg;
}
