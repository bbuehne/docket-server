// The queue as a list: one line an item until it is opened, in its group, its
// session and its project; and what is held for the person to look at.

import { session } from '../shared/api.js';
import { agoNode, asText, clock, el, focusCard, since, toMillis } from '../shared/dom.js';
import { countWords, filesOf } from './files.js';
import { drawItem, resolve, respond, said } from './items.js';
import { colorOf, isDeferred, isMovedOn, projectOf, projectPill, showProject } from './projects.js';
import { keyOf, render, state, unsettled } from './state.js';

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

function compactRow(target, item) {
  const key = keyOf(target.id, item.id);
  const meta = item.meta || {};
  const marks = [];
  marks.push(el('span', { class: 'chip', text: item.kind === 'task' ? 'task' : 'question' }));
  if (meta.priority) marks.push(el('span', { class: `chip ${asText(meta.priority)}`, text: asText(meta.priority) }));
  if (meta.ifUnanswered === 'blocked') marks.push(el('span', { class: 'chip blocked', text: 'blocked' }));
  const files = filesOf(item).length;
  if (files) marks.push(el('span', { class: 'chip', text: countWords(files) }));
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
    el('span', { class: 'row-marks' }, [...marks, askedAt(item), el('span', { class: 'row-open', 'aria-hidden': 'true', text: '▾' })]),
  ]);
}

function card(target, item) {
  const key = keyOf(target.id, item.id);
  if (!isOpen(key)) return compactRow(target, item);
  const draft = state.drafts.get(key);
  const signature = JSON.stringify([
    item, target.endedAt || null, state.view.project, state.view.openAll, colorOf(projectOf(target).key), state.latest.get(key) || null, state.busy.has(key), state.errors.get(key) || null,
    draft ? draft.picks : [],
  ]);
  const kept = state.cards.get(key);
  if (kept && kept.signature === signature) return kept.node;
  const node = drawItem(target, item);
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
