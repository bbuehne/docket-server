// Answers on their way to a session. Each is signed when it is given, then
// held here a few seconds so it can be undone, and sent at once when the page
// is left: an answer is never lost because someone was quick to close it.

import { call, session } from '../shared/api.js';
import { asText } from '../shared/dom.js';
import { fromReply } from './live.js';
import { signed } from './signed.js';
import { CLIENT, keyOf, render, state, unsettled } from './state.js';

const HOLD = 6000;
const UNDO_STORE = 'docket.undo';     // 'no' where the person wants none
const UNSENT_STORE = 'docket.unsent'; // what is being held, should the browser stop

export function said(response) {
  const body = response.body || {};
  const words = asText(body.text).trim();
  // A follow-up keeps what the first response carried: say it the same way.
  let action = response.action;
  if (action === 'followup') {
    action = typeof body.isDone === 'boolean' ? 'finish' : typeof body.isDeferred === 'boolean' ? 'defer'
      : body.group ? 'send' : 'answer';
  }
  switch (action) {
    case 'finish':
      return (body.isDone ? 'Done' : "Can't do it") + (words ? `: ${words}` : '');
    case 'defer':
      return body.isDeferred ? 'Set aside' : 'Brought back';
    case 'discuss':
      return 'Talk it over';
    case 'send':
      return 'Send what I have';
    case 'keep':
      return 'Keep what Claude chose';
    case 'decline':
      return 'Dismissed, without an answer';
    default: {
      const picked = (body.choices || []).map(asText).join(', ');
      return [picked, words].filter(Boolean).join(' — ');
    }
  }
}

// What the person is writing, picking or ticking under an item. Picks and
// ticks are of the question as it was asked: asked anew, they are let go.
// Words stay, unless the item went and another came back under its id.
export function draftOf(key, item) {
  const asked = JSON.stringify([item.kind, item.title, item.content]);
  let draft = state.drafts.get(key);
  if (!draft || (draft.isGone && draft.asked !== asked)) draft = { text: '', picks: [], ticks: [], asked };
  if (draft.asked !== asked) Object.assign(draft, { picks: [], ticks: [] });
  draft.asked = asked;
  draft.isGone = false;
  state.drafts.set(key, draft);
  return draft;
}

// What a person writes goes with these, and is let go once they are sent.
const hasWords = action => action === 'answer' || action === 'finish' || action === 'change';

async function prepare(target, item, action, extra) {
  const draft = state.drafts.get(keyOf(target.id, item.id));
  const text = draft ? draft.text : '';
  const body = await signed(target.id, item.id, {
    action, itemRevision: item.revision, client: CLIENT, sentAt: Date.now() / 1000, ...extra,
  }, item);
  return { key: keyOf(target.id, item.id), target: target.id, item: item.id, revision: item.revision, action, body, draft, text };
}

// Nothing is waited for before the call goes out: the page may be closing.
async function post(one, isLeaving = false) {
  const { key, action, draft } = one;
  state.busy.add(key);
  state.going.set(key, one);
  state.errors.delete(key);
  try {
    const sending = call('POST', `/v1/targets/${encodeURIComponent(one.target)}/items/${encodeURIComponent(one.item)}/responses`,
      one.body, false, isLeaving);
    render();
    fromReply(await sending);
    if (hasWords(action)) {
      // What was written while it was on its way was not sent: it stays.
      if (draft && draft.text !== one.text) draft.picks = [];
      else state.drafts.delete(key);
    }
    return true;
  } catch (error) {
    // Signed out while it was on its way: nobody's to show.
    if (session.me === one.who) refuse(key, error);
    return false;
  } finally {
    // Another may be held by now.
    if (!state.held) keep(null);
    state.going.delete(key);
    state.busy.delete(key);
    render();
  }
}

function refuse(key, error) {
  state.errors.set(key, error.message);
  if (state.view.open !== key) state.notSent = key;
}

// Sent now, for what isn't undone here: votes, and many at once.
export async function respond(target, item, action, extra) {
  const key = keyOf(target.id, item.id);
  if (state.busy.has(key)) return false;
  state.busy.add(key);
  state.errors.delete(key);
  render();
  try {
    const one = await prepare(target, item, action, extra);
    return await post({ ...one, who: session.me });
  } catch (error) {
    refuse(key, error);
    return false;
  } finally {
    state.busy.delete(key);
    render();
  }
}

export function canUndo() {
  try {
    return localStorage.getItem(UNDO_STORE) !== 'no';
  } catch {
    return true;
  }
}

export function setUndo(isOn) {
  try {
    if (isOn) localStorage.removeItem(UNDO_STORE);
    else localStorage.setItem(UNDO_STORE, 'no');
  } catch {
    // As it was, then.
  }
}

let timer = null;

// Gives an answer: the next question comes up, and this one can be undone
// until it goes. Giving another sends the one before.
export async function give(target, item, action, extra) {
  const key = keyOf(target.id, item.id);
  if (state.busy.has(key) || (state.held && state.held.key === key)) return;
  const next = following(key);
  sendHeld();
  state.busy.add(key);
  state.errors.delete(key);
  state.notSent = null;
  render();
  const who = session.me;
  let one;
  try {
    one = { ...await prepare(target, item, action, extra), who };
  } catch (error) {
    refuse(key, error);
    return;
  } finally {
    state.busy.delete(key);
    render();
  }
  state.answered += 1;
  if (!canUndo() || document.hidden) {
    if (await post(one)) moveOn(key, next);
    else state.answered -= 1;
    render();
    return;
  }
  // Another given while this one was being signed goes first.
  sendHeld();
  state.held = one;
  keep(one);
  timer = setTimeout(() => sendHeld(), HOLD);
  moveOn(key, next);
  render();
}

export async function sendHeld(isLeaving = false) {
  const one = state.held;
  clearTimeout(timer);
  state.held = null;
  if (one && !await post(one, isLeaving)) {
    state.answered -= 1;
    render();
  }
}

export function undo() {
  const one = state.held;
  if (!one) return;
  clearTimeout(timer);
  state.held = null;
  keep(null);
  state.answered -= 1;
  open(one.key);
}

// What to look at next: what follows in the queue, else the first of it.
function following(key) {
  const at = state.sequence.indexOf(key);
  return [...state.sequence.slice(at + 1), ...state.sequence.slice(0, Math.max(at, 0))].find(one => one !== key);
}

// With nothing else waiting, a wide page stays where it is and says what was given.
function moveOn(key, next) {
  if (state.view.open !== key || state.view.vote) return;
  if (!next && state.isWide) return;
  state.view.open = next || null;
  state.cameUpAt = performance.now();
}

export function open(key) {
  Object.assign(state.view, { open: key, panel: null, isAll: false });
  if (state.notSent === key) state.notSent = null;
  render();
}

// The second press of a double one would land on the question that came up in
// between: it isn't an answer to that.
export const isStray = event => event.detail > 1 || performance.now() - state.cameUpAt < 300;

// The browser may be stopped with an answer still here. The next visit says so.
function keep(one) {
  try {
    if (!one) localStorage.removeItem(UNSENT_STORE);
    else if (hasWords(one.action)) {
      localStorage.setItem(UNSENT_STORE, JSON.stringify({ who: one.who, key: one.key, revision: one.revision, said: said(one), text: one.text }));
    }
  } catch {
    // Then only leaving the page as usual sends it.
  }
}

export function recallUnsent() {
  let kept = null;
  try {
    kept = JSON.parse(localStorage.getItem(UNSENT_STORE) || 'null');
  } catch {
    return;
  }
  // Another tab may be holding one still.
  if (!kept || state.held || kept.who !== session.me) return;
  keep(null);
  const [target, id] = kept.key.split('/');
  const { items = [], decided = [] } = state.targets.get(target) || {};
  const item = [...items, ...decided].find(one => one.id === id);
  if (!item || item.revision !== kept.revision || unsettled(state.latest.get(kept.key))) return;
  draftOf(kept.key, item).text ||= kept.text;
  refuse(kept.key, new Error(`Your answer, "${kept.said}", may not have been sent: the page closed first. Give it again.`));
}

window.addEventListener('pagehide', () => sendHeld(true));
document.addEventListener('visibilitychange', () => { if (document.hidden) sendHeld(true); });
