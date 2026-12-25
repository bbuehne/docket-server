// A page that a tool made to show a question's files in, framed on the review
// page. It is told what to show, and can point at something to vote on. It
// can't vote, write or send: those controls are ours and outside the frame.

import { asText, el } from '../shared/dom.js';

const POINTS_EVERY = 250;

// The page a question names, if it does.
export function madePageOf(item) {
  const page = ((item.content || {}).files || {}).page;
  return page && typeof page === 'object' && typeof page.digest === 'string' ? page : null;
}

// `where`: its address; `told`: what it may show; `point`: called with the number it points at.
export function frameOf(where, told, point) {
  let last = 0;
  // Its own rules (Havresac sends them) and these both hold: scripts, and nothing else.
  const frame = el('iframe', { sandbox: 'allow-scripts', referrerpolicy: 'no-referrer', title: 'Page made by Claude', src: where });
  // It has no name an address could be checked against, so what counts is which window speaks.
  frame.addEventListener('load', () => frame.contentWindow.postMessage({ type: 'docket:show', ...told }, '*'));
  const heard = event => {
    if (!frame.isConnected || event.source !== frame.contentWindow) return;
    const said = event.data;
    if (!said || said.type !== 'docket:point' || !Number.isInteger(said.number) || Date.now() - last < POINTS_EVERY) return;
    last = Date.now();
    point(said.number);
  };
  window.addEventListener('message', heard);
  return el('div', { class: 'made' }, [
    el('p', { class: 'made-by', text: 'Page made by Claude. Never type a password here.' }), frame]);
}

export const toldOf = (files, addressOf) => ({
  files: files.map((one, number) => ({ label: asText(one.label), type: asText(one.type) || null, url: addressOf(number) })),
});
