import { t } from './locale.js';
export const $ = (id) => document.getElementById(id);
export function text(id, value) {
  const el = $(id);
  if (el && el.textContent !== t(value)) el.textContent = value;
}
export function show(id, visible) {
  const el = $(id);
  if (el) el.hidden = !visible;
}
