// What waits for the person, put together: every question and task, every
// answer held for their review and every stakeholder question is one entry, in
// the section that says what its waiting costs.

import { session } from '../shared/api.js';
import { asText, toMillis } from '../shared/dom.js';
import { said } from './given.js';
import { answerOf } from './decided.js';
import { answeredBy } from './signed.js';
import { groupByProject, isDeferred, isMovedOn, itemText, projectOf } from './projects.js';
import { keyOf, state, unsettled } from './state.js';

const SECTIONS = [
  ['stopped', 'Claude has stopped'],
  ['review', 'Needs your review'],
  ['soon', 'Holding some work up'],
  ['people', 'From people'],
  ['any', 'When you have a minute'],
  ['sent', 'On its way to Claude'],
  ['ended', 'From sessions that have ended'],
  ['chosen', 'Claude already chose'],
  ['aside', 'Set aside'],
  ['see', 'Shared with you to see'],
  ['changeable', 'Answered: you can still change these'],
  ['decided', 'Decided'],
];
// These wait for the person; the rest is there to be looked up.
const WAITING = ['stopped', 'soon', 'any'];
const PRIORITY = { high: 0, medium: 1, low: 2 };

function sectionOf(target, item, key) {
  const { ifUnanswered } = item.meta || {};
  if (target.access === 'see') return 'see';
  if (unsettled(state.latest.get(key)) || state.going.has(key) || (state.held && state.held.key === key)) return 'sent';
  if (isDeferred(item)) return 'aside';
  if (isMovedOn(item)) return 'chosen';
  if (target.endedAt) return 'ended';
  return { blocked: 'stopped', wait: 'soon' }[ifUnanswered] || 'any';
}

function itemEntry(project, target, item) {
  const key = keyOf(target.id, item.id);
  const meta = item.meta || {};
  const section = sectionOf(target, item, key);
  return { key, section, project, target, item, id: asText(item.id), title: asText(item.title), at: toMillis(meta.askedAt),
    priority: PRIORITY[meta.priority] ?? 1, group: WAITING.includes(section) ? asText(meta.group) : '',
    needs: WAITING.includes(section) && !meta.heldAnswer, text: itemText(target, item) };
}

// A decision the session still keeps. What is on its way to change one is listed with the rest that is.
function decidedEntry(project, target, item) {
  const key = keyOf(target.id, item.id);
  const isGoing = unsettled(state.latest.get(key)) || state.going.has(key) || (state.held && state.held.key === key);
  return { key, section: isGoing ? 'sent' : 'changeable', project, target, item, isDecision: true, id: asText(item.id), title: asText(item.title),
    at: toMillis(item.decidedAt), priority: 1, group: '', needs: false, text: `${itemText(target, item)}\n${answerOf(item)}` };
}

// An id used again for a new question is that question. A session that takes no changes has none to list.
const decidedIn = target => (!(target.actions || []).includes('change') ? [] : target.decided || []).filter(one => !target.items.some(item => item.id === one.id));

function reviewEntry(response) {
  const target = state.targets.get(response.target);
  const item = answeredBy(target, response);
  const title = item ? asText(item.title) : asText(response.title) || '(no longer queued)';
  return { key: `review/${response.id}`, section: 'review', response, target, needs: true, priority: 1, group: '',
    project: target ? projectOf(target) : { key: '', name: 'A session', label: 'A session', root: '' },
    id: asText(response.item), title, at: toMillis(response.receivedAt), text: `${response.item}\n${title}\n${said(response)}` };
}

// Whether a stakeholder question waits for this person, rather than others.
function isTheirTurn(question) {
  if (question.state === 'draft') return true;
  if (!question.mine) return !question.answers.length;
  return [...question.answers, ...question.uploads].some(one => !one.passedOnAt);
}

function questionEntry(question, projects) {
  const at = question.mine ? `${asText(question.machine)}\u0001${asText(question.root)}` : null;
  const known = projects.find(one => (at ? one.key.toLowerCase() === at.toLowerCase()
    : one.owner === question.owner && one.name === question.project));
  const name = asText(question.project);
  const isDecided = question.state === 'decided';
  return { key: `s/${question.id}`, section: isDecided ? 'decided' : 'people', question, needs: !isDecided && isTheirTurn(question), priority: 1, group: '',
    project: known || { key: at || `${asText(question.owner)}\u0001${name}`, name, root: asText(question.root), label: at ? name : `${name} (${asText(question.owner)})` },
    id: `s${question.id}`, title: asText(question.title), at: toMillis(question.sentAt || question.createdAt),
    text: [`s${question.id}`, question.title, question.context, question.project, question.owner, ...question.options].map(asText).join('\n') };
}

export function readQueue() {
  const projects = groupByProject([...state.targets.values()].filter(target => Array.isArray(target.items) && (target.items.length || (target.decided || []).length)));
  const entries = [
    ...state.review.map(reviewEntry),
    ...projects.flatMap(project => project.sessions.flatMap(target => target.items.map(item => itemEntry(project, target, item)))),
    ...projects.flatMap(project => project.sessions.flatMap(target => decidedIn(target).map(item => decidedEntry(project, target, item)))),
    ...state.stakeholder.filter(one => one.state !== 'withdrawn').map(one => questionEntry(one, projects)),
  ];
  // A project may be here for a stakeholder question alone.
  for (const { project } of entries) if (project.key && !projects.some(one => one.key === project.key)) projects.push({ ...project, sessions: [] });
  return { entries, projects: projects.sort((a, b) => a.label.localeCompare(b.label)) };
}

export const KINDS = {
  all: ['Everything', () => true],
  stopped: ['Claude has stopped', one => one.section === 'stopped'],
  question: ['Questions', one => Boolean(one.item) && one.item.kind !== 'task'],
  task: ['Tasks', one => Boolean(one.item) && one.item.kind === 'task'],
  people: ['From people', one => Boolean(one.question) || Boolean(one.response && one.response.person && one.response.person !== session.me)],
};

export const isNarrowed = () => Boolean(state.view.project || state.view.kind !== 'all' || state.view.search.trim());

function passes(entry) {
  const { project, kind, search } = state.view;
  if (project && entry.project.key.toLowerCase() !== project.toLowerCase()) return false;
  if (!KINDS[kind][1](entry)) return false;
  const text = entry.text.toLowerCase();
  return search.trim().toLowerCase().split(/\s+/).every(word => text.includes(word));
}

// Compared from the left.
const byRank = (a, b) => {
  const at = a.findIndex((one, index) => one !== b[index]);
  return at < 0 ? 0 : a[at] < b[at] ? -1 : 1;
};

// Questions of one group are answered together, so they stay together, in
// their own order, where the first of them goes.
function inOrder(entries, rankOf) {
  const units = new Map();
  for (const entry of entries) {
    const unit = entry.group ? `${entry.target.id}\n${entry.group}` : entry.key;
    if (!units.has(unit)) units.set(unit, []);
    units.get(unit).push(entry);
  }
  return [...units.values()].map(all => ({ all, rank: all.map(rankOf).sort(byRank)[0] }))
    .sort((a, b) => byRank(a.rank, b.rank)).flatMap(one => one.all);
}

const newestFirst = one => [-(one.at ?? 0)];
const mostUrgentFirst = one => [one.needs ? 0 : 1, one.priority, one.at || Infinity];

// The sections as they are listed. A folded one says only how many it holds,
// but what is looked for is always shown.
export function sectionsOf(entries) {
  const shown = entries.filter(passes);
  const { order, hideMoved, hideDeferred, search } = state.view;
  // A group goes where its most urgent question does.
  for (const one of shown) {
    if (one.group) {
      const together = shown.filter(other => other.group === one.group && other.target === one.target).map(other => other.section);
      one.under = WAITING.find(section => together.includes(section));
    } else one.under = one.section;
  }
  const folds = { chosen: hideMoved, aside: hideDeferred, changeable: !state.changeableOpen, decided: !state.decidedOpen };
  const section = (id, label, under, rankOf) => ({ id, label, entries: inOrder(under, rankOf),
    canFold: id in folds, isFolded: Boolean(folds[id]) && !search.trim() });
  const waiting = shown.filter(one => WAITING.includes(one.under));
  let sections = SECTIONS.map(([id, label]) => section(id, label, shown.filter(one => one.under === id), id === 'decided' || id === 'changeable' ? newestFirst : mostUrgentFirst));
  if (order !== 'urgent') {
    const first = order === 'newest' ? [section('waiting', 'Newest first', waiting, newestFirst)]
      : [...new Set(waiting.map(one => one.project))].map(project => section('project', project.label, waiting.filter(one => one.project === project), mostUrgentFirst))
        .sort((a, b) => a.label.localeCompare(b.label));
    sections = [sections.find(one => one.id === 'review'), ...first, ...sections.filter(one => one.id !== 'review' && !WAITING.includes(one.id))];
  }
  return sections.filter(one => one.entries.length);
}
