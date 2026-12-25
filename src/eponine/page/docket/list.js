// The queue as a list: one line an item until it is opened, in its group, its
// session and its project; and what is held for the person to look at.

import { session } from '../shared/api.js';
import { agoNode, asText, clock, el, focusCard, since, toMillis } from '../shared/dom.js';
import { countWords, filesOf } from './files.js';
import { drawItem, resolve, respond, said } from './items.js';
import { colorOf, isDeferred, isMovedOn, projectOf, projectPill, showProject } from './projects.js';
import { keyOf, render, state, unsettled } from './state.js';
import { aroundPlace, nameTab } from './review.js';
import { drawStakeholderAlone } from './stakeholders.js';
import { openVoting, voteOf } from './votes.js';

// A card is rebuilt only when what it shows changed, so a box being typed in
// keeps its focus while other items come and go.
// An item shows as one compact row (its title and what marks it) until it is
// opened: a long queue then fits on a screen. An item being answered, or with
// something to say, stays open.
function isOpen(key) {
  return state.view.openAll || state.opened.has(key) || state.busy.has(key) || state.errors.has(key);
}

// How long it has waited, on the row; when it was asked, on pointing.
function askedAt(item) {
  const when = (item.meta || {}).askedAt;
  const ms = toMillis(when);
  if (ms === null) return null;
  return el('time', { class: 'row-time', datetime: new Date(ms).toISOString(), title: `Asked ${clock(when)}`, text: since(when) });
}

// What most needs saying of an item before it is opened.
function rowNote(item) {
  const meta = item.meta || {};
  const words = isMovedOn(item) ? (meta.assumption ? `Went with: ${asText(meta.assumption)}` : null)
    : meta.recommend ? `Claude would pick: ${asText(meta.recommend)}` : null;
  return words ? el('span', { class: 'row-note', text: words }) : null;
}

function compactRow(target, item, from = null) {
  const key = keyOf(target.id, item.id);
  const meta = item.meta || {};
  const marks = [];
  marks.push(el('span', { class: 'chip', text: item.kind === 'task' ? 'task' : 'question' }));
  if (meta.priority) marks.push(el('span', { class: `chip ${asText(meta.priority)}`, text: asText(meta.priority) }));
  if (meta.ifUnanswered === 'blocked') marks.push(el('span', { class: 'chip blocked', text: 'blocked' }));
  const files = filesOf(item).length;
  if (files) marks.push(el('span', { class: 'chip', text: countWords(files) }));
  const asks = voteOf(item);
  if (asks) marks.push(el('span', { class: 'chip', text: asks.vote ? 'vote' : 'comment' }));
  if (isMovedOn(item)) marks.push(el('span', { class: 'chip', text: 'moved on' }));
  if (isDeferred(item)) marks.push(el('span', { class: 'chip', text: 'set aside' }));
  const waiting = state.latest.get(key);
  if (unsettled(waiting)) marks.push(el('span', { class: 'chip', text: waiting.state === 'review' ? 'held for review' : 'answered' }));
  return el('button', {
    type: 'button',
    class: 'item-row',
    'aria-expanded': 'false',
    title: 'Open to answer',
    'data-focus': `${key}/row`,
    onclick: () => { state.opened.add(key); render(); focusCard(key); },
  }, [
    el('span', { class: 'row-title' }, [el('span', { class: 'item-id', text: asText(item.id) }), asText(item.title)]),
    el('span', { class: 'row-marks' }, [from, ...marks, askedAt(item), el('span', { class: 'row-open', 'aria-hidden': 'true', text: '▾' })]),
    rowNote(item),
  ]);
}

function card(target, item, from = null) {
  const key = keyOf(target.id, item.id);
  if (!isOpen(key)) return compactRow(target, item, from);
  const draft = state.drafts.get(key);
  const signature = JSON.stringify([
    item, target.endedAt || null, state.view.project, state.view.openAll, state.view.vote === key, colorOf(projectOf(target).key), state.latest.get(key) || null, state.busy.has(key), state.errors.get(key) || null,
    draft ? draft.picks : [],
  ]);
  const kept = state.cards.get(key);
  if (kept && kept.signature === signature) return kept.node;
  const node = aroundPlace(drawItem(target, item));
  state.cards.set(key, { signature, node });
  return node;
}

function drawGroup(target, name, items) {
  const open = items.find(item => item.status === 'open' && !unsettled(state.latest.get(keyOf(target.id, item.id))));
  const head = el('div', { class: 'group-head' }, [
    el('span', { text: `Group: ${name}` }),
    el('button', {
      type: 'button',
      class: 'quiet',
      disabled: !open,
      'data-focus': `${target.id}/group/${name}`,
      text: 'Send what I have',
      onclick: () => respond(target, open, 'send', { group: name }),
    }),
  ]);
  return el('div', { class: 'group' }, [head, ...items.map(item => card(target, item))]);
}

function drawTarget(target, shownItems, several = true) {
  const items = shownItems || (Array.isArray(target.items) ? target.items : []);
  const where = [asText(target.machine), asText(target.repoRoot || target.root)].filter(Boolean).join(' · ');
  // A project's only session needs no heading of its own, unless it ended.
  const children = (!several && !target.endedAt) ? [] : [
    el('h3', { class: 'session-head' }, [
      el('span', { text: target.name || target.id }),
      el('span', { class: 'where', text: where + (target.endedAt ? ' · ended' : '') }),
    ]),
  ];
  const seen = new Set();
  for (const item of items) {
    const group = asText((item.meta || {}).group);
    if (!group) {
      children.push(card(target, item));
    } else if (!seen.has(group)) {
      seen.add(group);
      children.push(drawGroup(target, group, items.filter(one => asText((one.meta || {}).group) === group)));
    }
  }
  return el('section', { class: `session${target.endedAt ? ' ended' : ''}` }, children);
}

// Whose an item is, where no heading above it says: its project, unless only
// that is shown, and its session where the project has several or it ended.
function drawFrom(project, target) {
  const session = [project.sessions.length > 1 ? asText(target.name || target.id) : null, target.endedAt ? 'ended' : null]
    .filter(Boolean).join(' · ');
  const parts = [state.view.project ? null : projectPill(project), session ? el('span', { class: 'where', text: session }) : null].filter(Boolean);
  return parts.length ? el('span', { class: 'from' }, parts) : null;
}

const askedMillis = item => toMillis((item.meta || {}).askedAt) ?? 0;

// Every project's items in one list. A group is answered together, so it stays
// together, in its own order.
function entriesOf(projects) {
  const entries = [];
  for (const project of projects) {
    for (const { target, items } of project.sessions) {
      const groups = new Map();
      for (const item of items) {
        const group = asText((item.meta || {}).group);
        if (group && groups.has(group)) {
          groups.get(group).items.push(item);
          continue;
        }
        const entry = { project, target, group, items: [item] };
        if (group) groups.set(group, entry);
        entries.push(entry);
      }
    }
  }
  return entries;
}

function drawEntry({ project, target, group, items }) {
  const from = drawFrom(project, target);
  if (!group && !isOpen(keyOf(target.id, items[0].id))) return card(target, items[0], from);
  return el('div', { class: 'placed' }, [from, group ? drawGroup(target, group, items) : card(target, items[0])]);
}

// The newest first, a group where its newest item goes. What has no time of
// its own comes last.
export function drawNewest(projects) {
  const at = entry => Math.max(...entry.items.map(askedMillis));
  return entriesOf(projects).map(entry => ({ entry, at: at(entry) })).sort((a, b) => b.at - a.at).map(one => drawEntry(one.entry));
}

// What holds Claude up first; under each heading the higher priority, then
// what has waited longest. A group goes where its most urgent item does.
const URGENCY = ['Blocked', 'Waiting', 'When you can', 'Went ahead', 'Set aside', 'Shared with you to see'];
const PRIORITY = { high: 0, medium: 1, low: 2 };

function urgencyOf(target, item) {
  if (target.access === 'see') return 5;
  if (isDeferred(item)) return 4;
  if (isMovedOn(item)) return 3;
  return { blocked: 0, wait: 1 }[(item.meta || {}).ifUnanswered] ?? 2;
}

export function drawUrgent(projects) {
  const ranked = entriesOf(projects).map(entry => ({
    entry,
    // Compared from the left: heading, priority, then when it was asked.
    rank: entry.items.map(item => [urgencyOf(entry.target, item), PRIORITY[(item.meta || {}).priority] ?? 1,
      askedMillis(item) || Infinity]).sort(byRank)[0],
  })).sort((a, b) => byRank(a.rank, b.rank));
  return URGENCY.flatMap((heading, index) => {
    const under = ranked.filter(one => one.rank[0] === index);
    return under.length ? [el('h2', { class: 'urgency', text: heading }), ...under.map(one => drawEntry(one.entry))] : [];
  });
}

function byRank(a, b) {
  const at = a.findIndex((one, index) => one !== b[index]);
  return at < 0 ? 0 : a[at] < b[at] ? -1 : 1;
}

// "21 questions, 6 tasks · 4 hidden by filters".
export function shownWords(shown, all) {
  const items = shown.flatMap(project => project.sessions.flatMap(one => one.items));
  const total = all.reduce((sum, project) => sum + project.sessions.reduce((n, target) => n + target.items.length, 0), 0);
  const tasks = items.filter(item => item.kind === 'task').length;
  const words = (n, one) => (n ? `${n} ${one}${n === 1 ? '' : 's'}` : null);
  return [[words(items.length - tasks, 'question'), words(tasks, 'task')].filter(Boolean).join(', '),
    total > items.length ? `${total - items.length} hidden by filters` : null].filter(Boolean).join(' · ');
}

// One question's files, to vote and comment on, with nothing else around them.
export function drawVoting() {
  const [session, id] = state.view.vote.split('/');
  if (session === 's') return drawStakeholderAlone(Number(id));
  const target = state.targets.get(session);
  const item = target && (target.items || []).find(one => one.id === id);
  if (item) state.opened.add(state.view.vote);
  nameTab(item);
  return [
    el('button', { type: 'button', class: 'quiet', text: '‹ Back to the docket', 'data-focus': 'voting/back',
      onclick: () => { openVoting(null); render(); if (item) focusCard(keyOf(session, id)); } }),
    ...(item ? [projectPill(projectOf(target)), card(target, item)]
      : [el('p', { class: 'empty', text: 'This has been answered, or is no longer waiting.' })]),
  ];
}

export function drawHeld(response) {
  const target = state.targets.get(response.target);
  const item = target && (target.items || []).find(one => one.id === response.item);
  const key = `review/${response.id}`;
  const busy = state.busy.has(key);
  const send = response.conflict === 'moved_on' ? 'Send as a correction'
    : (response.conflict === 'gone' || response.conflict === 'rejected' || !item) ? 'Send as a follow-up'
      : 'Send anyway';
  const refusal = state.errors.get(key);
  return el('article', { class: 'held' }, [
    target ? projectPill(projectOf(target)) : null,
    el('p', { class: 'title' }, [el('span', { class: 'item-id', text: asText(response.item) }),
      item ? asText(item.title) : '(no longer queued)']),
    el('p', { class: 'muted' }, [[target ? target.name : 'A session',
      response.person && response.person !== session.me ? `answered by ${asText(response.person)}` : null,
      asText(response.client)].filter(Boolean).join(' · '), ' · ', agoNode(response.receivedAt)]),
    el('p', { class: 'text', text: `Said: ${said(response)}` }),
    response.reason ? el('p', { class: 'note warn', text: asText(response.reason) }) : null,
    el('div', { class: 'row' }, [
      el('button', { type: 'button', disabled: busy, text: send, 'data-focus': `${key}/send`, onclick: () => resolve(response, 'send') }),
      el('button', { type: 'button', class: 'quiet', disabled: busy, text: 'Dismiss', 'data-focus': `${key}/dismiss`, onclick: () => resolve(response, 'dismiss') }),
    ]),
    refusal ? el('p', { class: 'note bad', role: 'alert', text: refusal }) : null,
  ]);
}

export function drawProject(project) {
  const count = project.sessions.reduce((sum, one) => sum + one.items.length, 0);
  const several = project.sessions.length > 1;
  const banner = state.view.project ? null : el('button', {
    type: 'button',
    class: `project-banner pc-${colorOf(project.key)}`,
    title: `Show only ${project.label}`,
    'data-focus': `${project.key}/banner`,
    onclick: () => showProject(project.key),
  }, [el('span', { class: 'project-name', text: project.label }), el('span', { class: 'count', text: `${count}` })]);
  return el('section', { class: 'project' }, [banner, ...project.sessions.map(one => drawTarget(one.target, one.items, several))]);
}
