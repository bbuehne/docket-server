// What the server has, read once and then kept up as it changes.

import { call, connected, credentialsOf, signedOutByServer } from '../shared/api.js';
import { showLink } from '../shared/header.js';
import { loadStakeholder } from './stakeholders.js';
import { keyOf, render, state, unsettled } from './state.js';

export async function loadAll() {
  const [listed, held] = await Promise.all([call('GET', '/v1/targets'), call('GET', '/v1/review'), loadStakeholder(false)]);
  if (!connected()) return;  // Signed out while it was on its way.
  state.targets = new Map(listed.targets.map(target => [target.id, target]));
  state.review = held.responses;
  // An answer that was on its way when the page last heard may have arrived
  // since: whatever still is, the lists say.
  for (const [key, response] of state.latest) if (unsettled(response)) state.latest.delete(key);
  for (const response of held.responses) note(response);
  for (const target of listed.targets) noteAnswersIn(target.items);
  render();
}

// What became of each item's newest response. The stream tells of every
// change in order, so while it is live it alone moves this on: the reply to a
// POST can arrive after the stream has told of later states, and would undo
// them. A reply counts only while the stream is down, until it reconnects and
// everything is read again.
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
  if (state.live) return;
  note(response);
  heldAgain(response);
}

// The live connection. EventSource can't send a key in a header, so the stream
// is read with fetch. After any gap, everything is read again: events missed
// while away are not replayed.
export async function listen() {
  if (state.stream) state.stream.abort();
  const stop = new AbortController();
  state.stream = stop;
  let wait = 1000;
  while (!stop.signal.aborted && connected()) {
    try {
      const how = credentialsOf();
      const answer = await fetch('/v1/events', {
        headers: how.headers,
        cache: 'no-store',
        credentials: how.credentials,
        signal: stop.signal,
      });
      if (answer.status === 401) {
        signedOutByServer();
        return;
      }
      if (!answer.ok || !answer.body) throw new Error(`events: ${answer.status}`);
      const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value.replace(/\r\n?/g, '\n');
        let cut;
        while ((cut = buffer.indexOf('\n\n')) >= 0) {
          const block = buffer.slice(0, cut);
          buffer = buffer.slice(cut + 2);
          const event = parseEvent(block);
          if (event.name === 'hello') {
            wait = 1000;
            await loadAll();
            state.live = true;
            showLink('live', 'Live');
          } else if (event.name) {
            await handle(event.name, event.data);
          }
        }
      }
      throw new Error('events: the stream ended');
    } catch {
      state.live = false;
      if (stop.signal.aborted) return;
      showLink('down', `Reconnecting in ${Math.round(wait / 1000)} s`);
      await new Promise(resolve => setTimeout(resolve, wait));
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
    noteAnswersIn(data.items);
  } else if (name === 'response') {
    note(data);
    heldAgain(data);
  } else if (name === 'stakeholder') {
    loadStakeholder(true).catch(() => {});
    return;
  }
  render();
}
