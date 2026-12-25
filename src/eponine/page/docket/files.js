// The files an item came with: recordings and videos to play, pictures to see,
// documents to open. They are held by Havresac, not by this server; a ticket
// from this server, good for a few hours, is what opens them there.

import { call, Refused, session } from '../shared/api.js';
import { $, asText, clock, el, fill } from '../shared/dom.js';
import { frameOf, keeping, madePageOf, toldOf } from './made.js';

// "target/item/bundle" -> { node, load }: kept across renders, so a recording
// goes on playing while the queue around it is drawn again.
const shown = new Map();
const KEPT = 40;
const LOOK_AGAIN = 5000;
// A player that fails asks for a fresh ticket, but not over and over.
const RETRY_AFTER = 60000;

export function forgetFiles() {
  shown.clear();
  $('stored').hidden = true;
}

// The link to everything stored, for someone signed in here, where this server has a
// place for files. (A pasted key can't follow a link: it goes in a header.)
export async function offerFiles() {
  try {
    const { address } = await call('GET', '/v1/files', undefined, true);
    $('stored').hidden = !address || !session.signedIn;
  } catch {
    $('stored').hidden = true;
  }
}

export function filesOf(item) {
  const files = (item.content || {}).files;
  return files && typeof files === 'object' && Array.isArray(files.items) ? files.items.filter(one => one && typeof one === 'object') : [];
}

export const countWords = count => `${count} ${count === 1 ? 'file' : 'files'}`;

function sizeWords(bytes) {
  if (typeof bytes !== 'number') return '';
  // Counted in 1024s, as the limits in Havresac's settings are.
  const [KB, MB, GB] = [1024, 1024 ** 2, 1024 ** 3];
  if (bytes < MB) return `${Math.max(1, Math.round(bytes / KB))} KB`;
  if (bytes < GB) return `${Number((bytes / MB).toFixed(bytes < 10 * MB ? 1 : 0))} MB`;
  return `${Number((bytes / GB).toFixed(1))} GB`;
}

// `beside`, if given, is what goes under each file: its vote and comment.
// `only`: the one file to show, of several; null for all. `isReading`: a
// document opens here, where there is room for it, and not only elsewhere.
export function drawFiles(target, item, beside = null, only = null, isReading = false) {
  const asked = filesOf(item);
  if (!asked.length) return null;
  const bundle = asText(item.content.files.bundle);
  const key = JSON.stringify([target.id, item.id, bundle, asked, isReading]);
  let entry = shown.get(key);
  if (!entry) {
    entry = makeEntry(target, item, asked, bundle, isReading);
    shown.set(key, entry);
    for (const [name, one] of shown) {
      if (shown.size <= KEPT) break;
      if (one !== entry && !one.node.isConnected) shown.delete(name);
    }
  }
  entry.put(beside);
  entry.show(only);
  entry.wake();
  return entry.node;
}

// Two recordings at once can't be compared.
function quietOthers(event) {
  for (const player of document.querySelectorAll('audio, video')) if (player !== event.target) player.pause();
}

// Phones show a document's first page at most inside another page, or none.
const canRead = () => navigator.pdfViewerEnabled === true && !matchMedia('(pointer: coarse)').matches;

function makeEntry(target, item, asked, bundle, isReading) {
  const node = el('section', { class: 'files', 'aria-label': 'Files' });
  const players = asked.map(() => null);
  const made = madePageOf(item);
  let frame = null;         // kept: what someone did in it isn't undone by a fresh look
  // What is only in the tool's page has no file: the bundle's are counted without it.
  const numbers = asked.map((one, at) => (one.digest ? asked.slice(0, at).filter(other => other.digest).length : null));
  const pageNumber = asked.filter(one => one.digest).length;
  const unders = asked.map(() => el('div', {}));
  let isLoading = false;
  let isSettled = false;    // nothing more can come: what never finished still may, if its sender tries again
  let timer = null;
  let loadedAt = 0;
  let shownOnly = null;

  const hideOthers = () => node.querySelectorAll('.file').forEach((one, number) => { one.hidden = shownOnly !== null && shownOnly !== number; });

  function say(rows, problem) {
    fill(node, ...(made ? [frame, el('div', { class: 'choices' }, rows)] : rows), problem ? el('div', { class: 'row' }, [
      el('span', { class: 'muted', text: problem }),
      el('button', { type: 'button', class: 'quiet', text: 'Look again', 'data-focus': `${target.id}/${item.id}/files/again`, onclick: load }),
    ]) : null);
    hideOthers();
  }

  const plain = words => asked.map((one, number) => row(one, number, numbers[number] === null ? null : el('p', { class: 'muted', text: words })));

  async function load() {
    if (isLoading) return;
    isLoading = true;
    clearTimeout(timer);
    timer = null;
    try {
      const pass = await call('POST', '/v1/files/tickets', item.opensWith || { target: target.id, item: item.id });
      const answer = await fetch(`${pass.address}/v1/view`, {
        headers: { Authorization: `Bearer ${pass.ticket}` }, cache: 'no-store', credentials: 'omit', referrerPolicy: 'no-referrer',
      });
      if (answer.status === 404) {
        // The item can be here before its files are announced.
        say(plain('Not here yet, or no longer kept.'), null);
        lookAgain();
        return;
      }
      if (!answer.ok) throw new Error(`${answer.status}`);
      const view = await answer.json();
      loadedAt = Date.now();
      if (made && !(frame && frame.isWhole)) frame = drawMade(view.files[pageNumber], pass);
      const rows = asked.map((one, number) => (numbers[number] === null ? row(one, number) : drawOne(one, number, view.files[numbers[number]], pass)));
      const states = [...numbers, made && !made.template ? pageNumber : null].filter(number => number !== null).map(number => view.files[number] || {});
      isSettled = states.every(file => file.state !== 'waiting' && file.why !== 'unfinished');
      say(rows, null);
      if (states.some(file => file.state === 'waiting')) lookAgain();
    } catch (error) {
      say(plain('Not available.'), error instanceof Refused && error.status === 404
        ? 'This server has no place for files, or this item is gone.' : "The files can't be reached just now.");
    } finally {
      isLoading = false;
    }
  }

  function lookAgain() {
    timer = setTimeout(() => { timer = null; if (node.isConnected) load(); }, LOOK_AGAIN);
  }

  const addressOf = (number, pass) => `${pass.address}/f/${encodeURIComponent(bundle)}/${numbers[number]}?t=${encodeURIComponent(pass.ticket)}`;

  function drawMade(file, pass) {
    const note = (kind, text) => el('div', { class: 'made' }, el('p', { class: kind, text }));
    if (!pass.pages) return note('note warn', 'Claude made a page for this, but this server has no place to show it from.');
    const isKept = typeof made.template === 'string';
    if (!isKept && !file) return note('note bad', "The page Claude made for this is missing.");
    if (!isKept && (file.digest !== made.digest || file.type !== 'text/html')) return note('note bad', 'This is not the page the question was asked with, so it is not shown.');
    if (!isKept && file.state === 'waiting') return note('muted', 'The page Claude made is still on its way…');
    if (!isKept && file.state !== 'ready') return note('muted', 'The page Claude made is no longer here.');
    const which = isKept ? `template/${encodeURIComponent(made.template)}/${encodeURIComponent(made.digest)}` : `${encodeURIComponent(bundle)}/${pageNumber}`;
    const where = `${pass.pages}/made/${which}?t=${encodeURIComponent(pass.ticket)}`;
    const drawn = frameOf(where, toldOf(asked, number => (numbers[number] === null ? null : addressOf(number, pass))), pointAt);
    drawn.isWhole = true;
    // To be used again: its owner's to say, and only of one that is new.
    if (isKept || !target.isMine) return drawn;
    const both = el('div', {}, [drawn, keeping(item.opensWith || { target: target.id, item: item.id }, made)]);
    both.isWhole = true;
    return both;
    return drawn;
  }

  // Marked, and in sight: choosing it is for the person to do.
  function pointAt(number) {
    const rows = [...node.querySelectorAll('.file')];
    if (!rows[number]) return;
    rows.forEach((one, at) => one.classList.toggle('pointed', at === number));
    rows[number].scrollIntoView({ block: 'nearest' });
  }

  function drawOne(one, number, file, pass) {
    if (!file) return row(one, number, el('p', { class: 'note bad', text: 'This file is missing.' }));
    // What was asked is what was signed for: a file that isn't it is not shown.
    if (file.digest !== one.digest) return row(one, number, el('p', { class: 'note bad', text: 'This is not the file the question was asked with, so it is not shown.' }));
    if (file.state === 'waiting') return row(one, number, el('p', { class: 'muted', text: 'Still on its way…' }));
    if (file.state === 'gone') return row(one, number, el('p', { class: 'muted', text: `Deleted ${clock(file.changedAt)}.` }));
    if (file.state !== 'ready') return row(one, number, el('p', { class: 'note warn', text: file.why === 'unfinished' ? 'It never finished arriving.' : 'It was refused: it is not the kind of file it was said to be.' }));
    const where = addressOf(number, pass);
    const save = el('a', { class: 'save', target: '_blank', rel: 'noopener noreferrer', text: 'Save', 'aria-label': `Save ${asText(one.label)}`, href: `${where}&save=1` });
    // In the tool's page it is shown already.
    return row(one, number, made ? null : viewer(one, number, file, where), save);
  }

  function viewer(one, number, file, where) {
    const focus = `${target.id}/${item.id}/files/${number}`;
    const label = asText(one.label);
    const family = asText(file.type).split('/')[0];
    if (family === 'image') {
      return el('a', { target: '_blank', rel: 'noopener noreferrer', title: 'Open full size', 'data-focus': focus, href: where },
        el('img', { src: where, alt: label, loading: 'lazy', referrerpolicy: 'no-referrer' }));
    }
    if (family === 'audio' || family === 'video') {
      const kept = players[number];
      if (kept) {
        // Its ticket had run out: go on from the same place with a new one.
        const at = kept.currentTime;
        kept.src = where;
        if (at > 0) kept.addEventListener('loadedmetadata', () => { kept.currentTime = at; }, { once: true });
        return kept;
      }
      const player = el(family, { controls: true, preload: 'metadata', playsinline: true, 'aria-label': label, 'data-focus': focus, src: where,
        onplay: quietOthers,
        onerror: () => {
          if (Date.now() - loadedAt > RETRY_AFTER) load();
          else say(plain('This browser could not play it. Look again, or save it and open it in another program.'), 'It could not be played.');
        } });
      players[number] = player;
      return player;
    }
    if (isReading) {
      const reader = el('div', { class: 'reader' }, el('a', { target: '_blank', rel: 'noopener noreferrer', 'data-focus': focus,
        text: 'Open in a tab of its own', 'aria-label': `Open ${label} in a tab of its own`, href: where }));
      if (file.type === 'application/pdf' && canRead()) reader.append(el('iframe', { src: where, title: label, referrerpolicy: 'no-referrer' }));
      return reader;
    }
    return el('a', { target: '_blank', rel: 'noopener noreferrer', 'data-focus': focus, text: 'Open', 'aria-label': `Open ${label}`, href: where });
  }

  const row = (one, number, ...what) => el('div', { class: 'file' }, [
    el('p', { class: 'file-name' }, [el('span', { text: asText(one.label) || 'A file' }), el('span', { class: 'muted', text: sizeWords(one.size) })]),
    ...what, unders[number],
  ]);

  say(plain('Fetching…'), null);
  // Looked at again when it comes back on screen with something still to come.
  const put = beside => unders.forEach((under, number) => {
    const node = beside && beside(number);
    if (under.firstChild !== (node || null)) fill(under, node);
  });
  const show = only => { shownOnly = only; hideOthers(); };
  return { node, put, show, wake: () => { if (!isSettled && !timer && !isLoading && !node.isConnected) load(); } };
}
