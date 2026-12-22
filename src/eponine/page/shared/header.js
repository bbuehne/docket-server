// The bar at the top of every page: whether it is connected, and its colours.

import { $ } from './dom.js';

export function showLink(kind, words) {
  const link = $('link');
  link.className = `link ${kind}`;
  link.textContent = words;
}

// The page's colours: follow the device (auto), or always dark or light.
// Kept on each device, as the filters are.
const THEME_STORE = 'docket.theme';

const THEMES = ['auto', 'dark', 'light'];

export function applyTheme(theme) {
  if (theme === 'auto') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  $('theme').textContent = `Theme: ${theme}`;
}

export function currentTheme() {
  try {
    const kept = localStorage.getItem(THEME_STORE);
    return THEMES.includes(kept) ? kept : 'auto';
  } catch {
    return 'auto';
  }
}

export function nextTheme() {
  const theme = THEMES[(THEMES.indexOf(currentTheme()) + 1) % THEMES.length];
  try {
    localStorage.setItem(THEME_STORE, theme);
  } catch {
    // This visit only.
  }
  applyTheme(theme);
}
