// Small helpers for the page: making elements, and saying things in words.
//
// Everything an item says was written by a model, and is shown as text only:
// nothing here or anywhere in the page builds HTML from strings, follows a link
// from an item, or runs anything it is sent. (tests/test_page.py refuses every
// way of writing markup into the page.)


export function el(tag, props, children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name === 'class') node.className = value;
    else if (name === 'text') node.textContent = String(value);
    else if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? '' : String(value));
  }
  for (const child of [].concat(children || [])) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

// Replaces what a node holds, leaving out what isn't there: the browser's own
// replaceChildren would write a missing one as the word "null". What was there
// already isn't taken out and put back, unless the order changed: a frame that
// is moved starts over, and what someone did in it is lost.
export function fill(node, ...children) {
  const wanted = children.filter(child => child !== null && child !== undefined && child !== false)
    .map(child => (child instanceof Node ? child : document.createTextNode(String(child))));
  for (const child of [...node.childNodes]) if (!wanted.includes(child)) child.remove();
  wanted.forEach((child, at) => { if (node.childNodes[at] !== child) node.insertBefore(child, node.childNodes[at] || null); });
}

export const $ = id => document.getElementById(id);
export const asText = value => (value === undefined || value === null ? '' : String(value));

export function toMillis(when) {
  if (typeof when === 'number') return when > 1e12 ? when : when * 1000;
  if (typeof when === 'string') {
    const parsed = Date.parse(when);
    return Number.isNaN(parsed) ? null : parsed;
  }
  return null;
}

// When something was, as a clock would say it: the time alone today, with the
// day before that, and the year too once it isn't this one.
export function clock(when) {
  const ms = toMillis(when);
  if (ms === null) return '';
  const at = new Date(ms);
  const now = new Date();
  const time = { hour: 'numeric', minute: '2-digit' };
  if (at.toDateString() === now.toDateString()) return at.toLocaleTimeString(undefined, time);
  return at.toLocaleString(undefined, {
    month: 'short', day: 'numeric', ...(at.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }), ...time,
  });
}

// How long since something, as short as it can be said: <1m, 12m, 3h, 7d. A
// whole unit counts once it has passed, so nothing looks older than it is.
export function since(when) {
  const at = toMillis(when);
  if (at === null) return '';
  const minutes = Math.floor((Date.now() - at) / 60000);
  if (minutes < 1) return '<1m';
  if (minutes < 60) return `${minutes}m`;
  if (minutes < 24 * 60) return `${Math.floor(minutes / 60)}h`;
  return `${Math.floor(minutes / (24 * 60))}d`;
}

// The same words as ago(), in a node that keeps up as time passes (tick()).
export function agoNode(when, props) {
  const at = toMillis(when);
  if (at === null) return null;
  return el('time', { ...props, datetime: new Date(at).toISOString(), 'data-ago': at, text: ago(at) });
}

// Brings every such node up to date where it is: nothing is drawn again, so
// nobody loses their place in what they are reading or writing.
export function tick() {
  for (const node of document.querySelectorAll('[data-ago]')) {
    const words = ago(Number(node.dataset.ago));
    if (node.textContent !== words) node.textContent = words;
  }
}

// Draws again, and puts the person back where they were: on the same control,
// with the cursor and the selection as they had them. A control that is gone,
// or can't be used just now, leaves them on the card it was on.
export function keepPlace(draw) {
  const held = document.activeElement;
  const name = held && held.dataset ? held.dataset.focus : null;
  const card = held && held.closest ? held.closest('[data-key]') : null;
  const key = card ? card.dataset.key : null;
  const isText = Boolean(name) && typeof held.selectionStart === 'number';
  const place = isText ? [held.selectionStart, held.selectionEnd, held.selectionDirection, held.scrollTop] : null;
  draw();
  if (!name && !key) return;
  if (document.activeElement === held && document.contains(held)) return;
  const again = name ? document.querySelector(`[data-focus="${CSS.escape(name)}"]`) : null;
  if (again) again.focus({ preventScroll: true });
  if (again && document.activeElement === again) {
    if (place) {
      again.setSelectionRange(place[0], place[1], place[2]);
      again.scrollTop = place[3];
    }
    return;
  }
  focusCard(key);
}

export function focusCard(key) {
  const card = key ? document.querySelector(`[data-key="${CSS.escape(key)}"]`) : null;
  if (card) card.focus({ preventScroll: true });
}

export function ago(when) {
  const at = toMillis(when);
  if (at === null) return '';
  const seconds = Math.max(0, Math.round((Date.now() - at) / 1000));
  if (seconds < 60) return 'just now';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.round(hours / 24)} days ago`;
}
