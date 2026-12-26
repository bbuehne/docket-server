// What the server has, read once and then kept up as it changes.

import { call, connected, credentialsOf, signedOutByServer } from '../shared/api.js';
import { $ } from '../shared/dom.js';
import { showLink } from '../shared/header.js';
import { loadStakeholder } from './stakeholders.js';
import { keyOf, render, state, unsettled } from './state.js';

// The server says something at least every 25 seconds. When nothing at all has
// come for this long, the connection is dead, whatever the browser thinks.
const SILENT = 60000;
// One still being made is given this long, when there is reason to look.
const SLOW = 5000;

// A page left open while the server was updated goes on running the old one.
// Every version's script has its own address, so the page the server gives now
// tells. Only said, never done: a reload would lose what is being written.
async function lookForNewer() {
  const mine = new URL(document.querySelector('script[type="module"]').src);
  try {
    const answer = await fetch('/docket', { cache: 'no-store', credentials: 'same-origin', referrerPolicy: 'no-referrer' });
    const [, now] = /<script type="module" src="([^"]+)"/.exec(await answer.text()) || [];
    if (answer.ok && now) $('outdated').hidden = now === mine.pathname + mine.search;
  } catch {
    // Looked for again at the next connection.
  }
}

export async function loadAll() {
  const [listed, held] = await Promise.all([call('GET', '/v1/targets'), call('GET', '/v1/review'), loadStakeholder(false)]);
  if (!connected()) return;  // Signed out while it was on its way.
  state.targets = new Map(listed.targets.map(target => [target.id, target]));
  state.review = held.responses;
  // An answer that was on its way when the page last heard may have arrived
  // since: whatever still is, the lists say.
  for (const [key, response] of state.latest) if (unsettled(response)) state.latest.delete(key);
  for (const response of held.responses) note(response);
  for (const target of listed.targets) noteAnswersIn([...target.items, ...(target.decided || [])]);
  render();
}

// What became of each item's newest response. The stream tells of every
// change in order, so what it told of an answer stands: the reply to a POST can
// arrive after the stream has told of later states, and would undo them.
function note(response) {
  const key = keyOf(response.target, response.item);
  const known = state.latest.get(key);
  if (!known || known.id === response.id || (response.receivedAt ?? 0) >= (known.receivedAt ?? 0)) {
    state.latest.set(key, response);
  }
}

// The server lists, with each item, its newest answer not yet settled: so
// after a reload the page still knows an answer is on its way, and offers no
// second one.
function noteAnswersIn(items) {
  for (const item of Array.isArray(items) ? items : []) {
    if (item.response) note(item.response);
  }
}

function heldAgain(response) {
  state.review = state.review.filter(one => one.id !== response.id);
  if (response.state === 'review') state.review.push(response);
}

export function fromReply(response) {
  const known = state.latest.get(keyOf(response.target, response.item));
  const isOlder = known && (known.id === response.id || (known.receivedAt ?? 0) > (response.receivedAt ?? 0));
  if (state.live && isOlder) return;
  note(response);
  heldAgain(response);
}

// The live connection. EventSource can't send a key in a header, so the stream
// is read with fetch. After any gap, everything is read again: events missed
// while away are not replayed.
let heardAt = 0;          // when the stream last said anything
let reconnect = () => {}; // drops the connection, or the wait for the next
let isWaiting = false;    // between two connections

// The network came back, or the page is looked at again: a connection that has
// been silent since is not waited for.
export function lookAgain() {
  if (state.stream && (isWaiting || Date.now() - heardAt > (state.live ? SILENT / 2 : SLOW))) reconnect();
}

export async function listen() {
  if (state.stream) state.stream.abort();
  const stop = new AbortController();
  state.stream = stop;
  let wait = 1000;
  while (!stop.signal.aborted && connected()) {
    const line = new AbortController();
    const drop = () => line.abort();
    stop.signal.addEventListener('abort', drop);
    const dropped = new Promise((_, reject) => {
      line.signal.addEventListener('abort', () => reject(new Error('events: dropped')));
    });
    dropped.catch(() => {});
    let silence = null;
    const heard = () => {
      heardAt = Date.now();
      clearTimeout(silence);
      silence = setTimeout(drop, SILENT);
    };
    reconnect = drop;
    try {
      heard();
      const how = credentialsOf();
      const answer = await fetch('/v1/events', {
        headers: how.headers,
        cache: 'no-store',
        credentials: how.credentials,
        signal: line.signal,
      });
      if (answer.status === 401) {
        signedOutByServer();
        return;
      }
      if (!answer.ok || !answer.body) throw new Error(`events: ${answer.status}`);
      const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = '';
      for (;;) {
        const { value, done } = await Promise.race([reader.read(), dropped]);
        if (done) break;
        heard();
        buffer += value.replace(/\r\n?/g, '\n');
        let cut;
        while ((cut = buffer.indexOf('\n\n')) >= 0) {
          const block = buffer.slice(0, cut);
          buffer = buffer.slice(cut + 2);
          const event = parseEvent(block);
          if (event.name === 'hello') {
            wait = 1000;
            await Promise.race([loadAll(), dropped]);
            state.live = true;
            showLink('live', 'Live');
            lookForNewer();
          } else if (event.name) {
            await Promise.race([handle(event.name, event.data), dropped]);
          }
        }
      }
      throw new Error('events: the stream ended');
    } catch {
      drop();
      clearTimeout(silence);
      stop.signal.removeEventListener('abort', drop);
      state.live = false;
      if (stop.signal.aborted) return;
      showLink('down', `Reconnecting in ${Math.round(wait / 1000)} s`);
      isWaiting = true;
      await new Promise(resolve => {
        const waited = setTimeout(resolve, wait);
        reconnect = () => { clearTimeout(waited); resolve(); };
      });
      isWaiting = false;
      wait = Math.min(wait * 2, 30000);
    }
  }
}

function parseEvent(block) {
  let name = '';
  const data = [];
  for (const line of block.split('\n')) {
    if (line.startsWith(':')) continue;
    const colon = line.indexOf(':');
    const field = colon < 0 ? line : line.slice(0, colon);
    const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '');
    if (field === 'event') name = value;
    else if (field === 'data') data.push(value);
  }
  let parsed = null;
  try {
    parsed = data.length ? JSON.parse(data.join('\n')) : null;
  } catch {
    parsed = null;
  }
  return { name, data: parsed };
}

async function handle(name, data) {
  if (!data) return;
  if (name === 'target') {
    const known = state.targets.get(data.id);
    state.targets.set(data.id, { ...(known || { items: [] }), ...data });
  } else if (name === 'queue') {
    const known = state.targets.get(data.target);
    if (!known) {
      // Waited for, so what the stream tells of next isn't undone by it.
      await loadAll().catch(() => {});
      return;
    }
    known.items = data.items;
    known.decided = data.decided || [];
    noteAnswersIn([...known.items, ...known.decided]);
  } else if (name === 'response') {
    note(data);
    heldAgain(data);
  } else if (name === 'stakeholder') {
    loadStakeholder(true).catch(() => {});
    return;
  }
  render();
}
