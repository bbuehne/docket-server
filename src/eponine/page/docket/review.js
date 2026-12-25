// The review page: one question and its files, large, with nothing else around
// them. How the files are laid out is the tool's to say (`layout` in the
// question's `content.files`), or goes by what they are. The votes, the comments
// and Send are the same in each.

import { asText, el, fill } from '../shared/dom.js';
import { drawFiles, filesOf } from './files.js';
import { madePageOf } from './made.js';
import { state } from './state.js';

// `gallery`: side by side. `compare`: the same, or one at a time in one place.
// `listen`: one below the other. `read`: one at a time, open to be read.
const LAYOUTS = ['gallery', 'compare', 'listen', 'read'];
const familyOf = one => asText(one.type).split('/')[0];

function layoutOf(item) {
  if (madePageOf(item)) return 'made';
  const asked = ((item.content || {}).files || {}).layout;
  if (LAYOUTS.includes(asked)) return asked;
  const families = filesOf(item).map(familyOf);
  if (families.some(one => one === 'audio' || one === 'video')) return 'listen';
  if (families.length && families.every(one => one === 'application')) return 'read';
  return families.length === 2 ? 'compare' : 'gallery';
}

// Which file is looked at, where one is shown at a time.
const looks = new Map();   // "target/item" -> { isSingle, at }

function lookOf(key, item) {
  const layout = layoutOf(item);
  const count = filesOf(item).length;
  let look = looks.get(key);
  if (!look) {
    look = { isSingle: layout === 'read', at: 0 };
    looks.set(key, look);
  }
  const canSwitch = count > 1 && (layout === 'compare' || layout === 'read');
  const isSingle = count > 1 && (layout === 'read' || (layout === 'compare' && look.isSingle));
  return { layout, canSwitch, only: isSingle ? Math.min(look.at, count - 1) : null };
}

// Side by side or one at a time, and which one. `again` draws the page anew.
function drawSwitch(key, item, again) {
  const { layout, canSwitch, only } = lookOf(key, item);
  if (!canSwitch) return null;
  const look = looks.get(key);
  const press = (name, words, isOn, change) => el('button', { type: 'button', 'aria-pressed': String(isOn),
    'data-focus': `${key}/look/${name}`, text: words, onclick: () => { change(); again(); } });
  return el('div', { class: 'look' }, [
    layout === 'compare' ? el('div', { class: 'segmented', role: 'group', 'aria-label': 'How to compare' }, [
      press('all', 'Side by side', only === null, () => { look.isSingle = false; }),
      press('one', 'One at a time', only !== null, () => { look.isSingle = true; }),
    ]) : null,
    only === null ? null : el('div', { class: 'segmented', role: 'group', 'aria-label': 'Which file' },
      filesOf(item).map((one, number) => press(`file/${number}`, asText(one.label) || `File ${number + 1}`, only === number,
        () => { look.at = number; }))),
  ]);
}

// Where the files are on the page that is open. It stays where it is while the
// card around it is drawn again: a frame that is moved starts over.
let place = { key: null, node: null };

function placeFor(key) {
  if (place.key !== key) place = { key, node: el('div', { class: 'reviewed' }) };
  return place.node;
}

// What a card being drawn holds until aroundPlace() puts the place in.
const standIn = node => (node.isConnected ? el('div', { 'data-stand-in': true }) : node);

// The files as they are laid out on the page that is open, `beside` under each.
export function drawReviewed(target, item, beside) {
  const key = `${target.id}/${item.id}`;
  const node = placeFor(key);
  // Switched without drawing the card again: what plays goes on.
  const look = () => {
    const { layout, only } = lookOf(key, item);
    fill(node, drawSwitch(key, item, () => {
      look();
      const button = node.querySelector('.look [aria-pressed="true"]:last-child, .look [aria-pressed="true"]');
      if (button) button.focus({ preventScroll: true });
    }), drawFiles(target, item, beside, only, layout === 'read'));
    node.dataset.layout = only === null ? layout : 'single';
  };
  look();
  return standIn(node);
}

// The card as drawn again, put around the place that is on the page already.
export function aroundPlace(card) {
  const gap = card.querySelector(':scope > [data-stand-in]');
  if (!gap) return card;
  const there = place.node.parentNode;
  there.className = card.className;
  fill(there, ...[...card.childNodes].map(child => (child === gap ? place.node : child)));
  return there;
}

// An installed app has no tabs, and what it opens outside may not be signed in.
const opensHere = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

// The way to a question's review page: a tab of its own, or here where there are none.
export function reviewLink(key, words, isMain, here) {
  if (opensHere()) return el('button', { type: 'button', class: isMain ? '' : 'quiet', 'data-focus': `${key}/page`, text: words, onclick: here });
  return el('a', { class: `button${isMain ? '' : ' quiet'}`, target: '_blank', rel: 'noopener', 'data-focus': `${key}/page`,
    href: `/docket?vote=${encodeURIComponent(key)}`, text: words });
}

let plainTitle = null;

// The tab is called what the question asks.
export function nameTab(item) {
  if (item) {
    plainTitle ??= document.title;
    document.title = asText(item.title);
  } else if (plainTitle !== null) {
    document.title = plainTitle;
    plainTitle = null;
  }
}

export const isReviewing = key => state.view.vote === key;
