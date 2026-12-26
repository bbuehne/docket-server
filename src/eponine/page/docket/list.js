// The queue as a list, a row for each entry under what its waiting costs; and
// the one entry that is open.

import { session } from '../shared/api.js';
import { agoNode, asText, clock, el, focusCard, since } from '../shared/dom.js';
import { countWords, filesOf } from './files.js';
import { answerOf, drawDecision } from './decided.js';
import { open, said } from './given.js';
import { drawItem, resolve } from './items.js';
import { colorOf, fromLine, projectOf } from './projects.js';
import { keepChosen } from './rail.js';
import { aroundPlace, nameTab } from './review.js';
import { drawQuestion, questionNote } from './stakeholders.js';
import { answeredBy, isExtra } from './signed.js';
import { keyOf, render, state } from './state.js';
import { openVoting, voteOf } from './votes.js';

// How long it has waited, on the row; when it was asked, on pointing.
const askedAt = (at, what) => (at === null ? null
  : el('time', { class: 'row-time', datetime: new Date(at).toISOString(), title: `${what} ${clock(at)}`, text: since(at) }));

// What else a row says of its entry, where there is something to say.
function rowNote({ key, item, response, question, section }) {
  if (question) return questionNote(question);
  if (response) return `${response.person && response.person !== session.me ? asText(response.person) : 'You'}: ${said(response)}`;
  if (section === 'sent') {
    const given = state.held && state.held.key === key ? state.held : state.going.get(key) || state.latest.get(key);
    return given ? `${given.state === 'review' ? 'Held for your review' : given.waiting === 'trust' ? 'Waiting for this device to be trusted' : 'You'}: ${said(given)}` : null;
  }
  if (section === 'changeable') return `${item.person && item.person !== session.me ? asText(item.person) : 'You'}: ${answerOf(item)}`;
  const meta = item.meta || {};
  if (section === 'chosen' && meta.assumption) return `Went with: ${asText(meta.assumption)}`;
  return meta.heldAnswer ? `Held in its group: ${asText(meta.heldAnswer)}` : null;
}

function marksOf({ item }) {
  if (!item) return [];
  const files = filesOf(item).length;
  const asks = voteOf(item);
  return [(item.meta || {}).priority === 'high' ? 'high priority' : null, files ? countWords(files) : null, asks ? (asks.vote ? 'vote' : 'comment') : null]
    .filter(Boolean).map(text => el('span', { class: 'mark', text }));
}

function drawRow(entry) {
  const { key, project, target, section } = entry;
  const note = rowNote(entry);
  const several = project.sessions && project.sessions.length > 1 && target ? asText(target.name || target.id) : null;
  return el('button', {
    type: 'button',
    class: `item-row in-${section} pc-${colorOf(project.key)}`,
    'aria-current': state.view.open === key && !state.view.panel ? 'true' : undefined,
    'data-focus': `${key}/row`,
    onclick: () => { open(key); window.scrollTo(0, 0); focusCard(entry.question ? entry.id : key); },
  }, [
    el('span', { class: 'row-title', text: entry.title }),
    note ? el('span', { class: 'row-note', text: note }) : null,
    el('span', { class: 'row-from' }, [
      el('span', { class: 'where-from', text: [project.label || project.name, several].filter(Boolean).join(' · ') }),
      el('span', { class: 'item-id', text: entry.id }), ...marksOf(entry), askedAt(entry.at, entry.isDecision ? 'Answered' : 'Asked'),
    ]),
  ]);
}

const FOLDS = {
  chosen: () => { state.view.hideMoved = !state.view.hideMoved; },
  aside: () => { state.view.hideDeferred = !state.view.hideDeferred; },
  changeable: () => { state.changeableOpen = !state.changeableOpen; },
  decided: () => { state.decidedOpen = !state.decidedOpen; },
};

export function drawSection({ id, label, entries, canFold, isFolded }, saved) {
  const rows = [];
  let group = '';
  for (const entry of isFolded ? [] : entries) {
    const mine = entry.group ? `${entry.target.id}/${entry.group}` : '';
    if (mine && mine !== group) rows.push(el('p', { class: 'group-name', text: `To answer together: ${entry.group}` }));
    group = mine;
    rows.push(drawRow(entry));
  }
  const clearable = id === 'chosen' && !isFolded;
  return el('section', { class: `section is-${id}` }, [
    el('h2', {}, canFold ? el('button', { type: 'button', class: 'plain fold', 'aria-expanded': String(!isFolded), 'data-focus': `fold/${id}`,
      text: `${label} (${entries.length})`, onclick: () => { FOLDS[id](); saved(); render(); } }) : label),
    ...rows,
    clearable ? el('button', { type: 'button', class: 'plain', 'data-focus': 'keep-chosen', text: `Keep all of these (${entries.length})`, onclick: () => keepChosen(entries) }) : null,
  ]);
}

// A card is rebuilt only when what it shows changed, so a box being typed in
// keeps its focus while other items come and go.
function card(target, item, isDecision = false) {
  const key = keyOf(target.id, item.id);
  const draft = state.drafts.get(key);
  const signature = JSON.stringify([
    item, target.endedAt || null, target.name, state.view.vote === key, colorOf(projectOf(target).key), state.latest.get(key) || null, state.busy.has(key), state.errors.get(key) || null,
    state.held && state.held.key === key, draft ? [draft.picks, draft.ticks] : [], state.usesKeys, isDecision, target.actions || [],
  ]);
  const kept = state.cards.get(key);
  if (kept && kept.signature === signature) return kept.node;
  const node = isDecision ? drawDecision(target, item) : aroundPlace(drawItem(target, item));
  state.cards.set(key, { signature, node });
  return node;
}

function drawHeld(entry) {
  const { response, target } = entry;
  const item = answeredBy(target, response);
  const { key } = entry;
  const busy = state.busy.has(key);
  const send = response.conflict === 'moved_on' ? 'Send as a correction'
    : (!item || (!isExtra(response) && (response.conflict === 'gone' || response.conflict === 'rejected'))) ? 'Send as a follow-up'
      : response.action === 'change' ? 'Send the change' : 'Send anyway';
  // Nothing is left to say of a question that is gone but was not answered.
  const canSend = item || response.action !== 'decline';
  const refusal = state.errors.get(key);
  const isTheirs = response.person && response.person !== session.me;
  return el('article', { class: 'held', 'data-key': key, tabindex: '-1' }, [
    fromLine(entry.project, target, entry.id, [agoNode(response.receivedAt)]),
    el('h2', { class: 'title', text: entry.title }),
    el('p', { class: 'holds soon', text: isTheirs ? `${asText(response.person)} ${response.action === 'change' ? 'wants to change their answer' : 'answered this'}. It goes to Claude only if you send it.`
      : 'Your answer was held, so you can look at it once more.' }),
    item && response.action === 'change' ? el('p', { class: 'muted', text: `The answer now: ${answerOf(item)}` }) : null,
    el('p', { class: 'text quoted', text: said(response) }),
    response.reason ? el('p', { class: 'note', text: asText(response.reason) }) : null,
    el('p', { class: 'muted', text: `Given on ${asText(response.client)}.` }),
    el('div', { class: 'row' }, [
      !canSend ? null : el('button', { type: 'button', disabled: busy, text: send, 'data-focus': `${key}/send`, onclick: () => resolve(response, 'send') }),
      el('button', { type: 'button', class: 'quiet', disabled: busy, text: 'Dismiss', 'data-focus': `${key}/dismiss`, onclick: () => resolve(response, 'dismiss') }),
    ]),
    refusal ? el('p', { class: 'note bad', role: 'alert', text: refusal }) : null,
  ]);
}

export function drawEntry(entry) {
  if (entry.response) return drawHeld(entry);
  return entry.question ? drawQuestion(entry.question, colorOf(entry.project.key)) : card(entry.target, entry.item, entry.isDecision);
}

// One question's files, to vote and comment on, with nothing else around them.
export function drawVoting() {
  const [session, id] = state.view.vote.split('/');
  const target = state.targets.get(session);
  const item = session === 's' ? state.stakeholder.find(one => one.id === Number(id) && one.state !== 'withdrawn')
    : target && (target.items || []).find(one => one.id === id);
  nameTab(item);
  return [
    el('button', { type: 'button', class: 'quiet', text: '‹ Back to the docket', 'data-focus': 'voting/back',
      onclick: () => { const key = state.view.vote; openVoting(null); if (item) state.view.open = key; render(); if (item) focusCard(session === 's' ? `s${id}` : key); } }),
    !item ? el('p', { class: 'empty', text: session === 's' ? 'This question was withdrawn, or is not yours to see.' : 'This has been answered, or is no longer waiting.' })
      : session === 's' ? drawQuestion(item) : card(target, item),
  ];
}
