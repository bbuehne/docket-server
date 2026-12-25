// A page that a tool made to show a question's files in, framed on the review
// page. It is told what to show, and can point at something to vote on. It
// can't vote, write or send: those controls are ours and outside the frame.

import { call } from '../shared/api.js';
import { asText, el, fill } from '../shared/dom.js';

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

// Under a new page, for its owner: keeping it to be used again. `asks`: the item
// it came with. A tool can propose a page, but nothing is kept until this is pressed.
export function keeping(asks, page) {
  const place = el('div', { class: 'keeping' });
  const say = (kind, text) => el('p', { class: kind, role: 'status', text });

  async function keep(button, body) {
    button.disabled = true;
    try {
      const kept = await call('POST', '/v1/files/templates', { ...asks, ...body });
      fill(place, say('note good', `Kept as the template "${asText(kept.name)}". Claude can use it from now on. You find it under Files, at the bottom of your docket.`));
    } catch (failure) {
      button.disabled = false;
      place.querySelectorAll('.note').forEach(one => one.remove());
      place.append(say('note bad', asText(failure.message)));
    }
  }

  function asNew() {
    const name = el('input', { type: 'text', maxlength: 80, 'aria-label': 'Name of the template', placeholder: 'Name, such as Colours on a room' });
    const about = el('input', { type: 'text', maxlength: 500, 'aria-label': 'What it is for', placeholder: 'What it is for, so Claude knows when to use it' });
    const button = el('button', { type: 'button', text: 'Keep', onclick: () => {
      if (name.value.trim()) keep(button, { name: name.value.trim(), about: about.value.trim() });
      else name.focus();
    } });
    return el('details', {}, [el('summary', { text: 'Keep as a template' }), el('div', { class: 'row' }, [name, about, button])]);
  }

  call('GET', '/v1/files/templates').then(({ templates }) => {
    const same = templates.find(one => one.digest === page.digest);
    const old = templates.find(one => one.id === page.changes);
    if (same) fill(place, say('muted', `This is your template "${asText(same.name)}".`));
    else if (old) {
      const button = el('button', { type: 'button', text: 'Use this version from now on', onclick: () => keep(button, {}) });
      fill(place, el('div', { class: 'row' }, [
        el('span', { text: `Claude made this as a new version of your template "${asText(old.name)}".` }), button]), asNew());
    } else fill(place, asNew());
  }).catch(() => {});   // Nothing to keep it with, then.
  return place;
}
