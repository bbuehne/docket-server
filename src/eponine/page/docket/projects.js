import { $, asText, el } from '../shared/dom.js';
import { optionLabel } from './items.js';
import { render, state } from './state.js';

export function projectOf(target) {
  const root = asText(target.project || target.repoRoot || target.root);
  const name = root.split(/[\\/]+/).filter(Boolean).pop() || asText(target.name) || 'Unnamed';
  const owner = target.owner ? asText(target.owner) : null;
  return { key: `${asText(target.machine)}\u0001${root}`, root, name, machine: asText(target.machine), owner,
    access: asText(target.access || 'owner'), muted: target.muted === true };
}

export function groupByProject(targets) {
  const byKey = new Map();
  for (const target of targets) {
    const project = projectOf(target);
    if (!byKey.has(project.key)) byKey.set(project.key, { ...project, sessions: [], lastSeen: 0 });
    const entry = byKey.get(project.key);
    entry.sessions.push(target);
    entry.lastSeen = Math.max(entry.lastSeen, target.lastSeen ?? 0);
  }
  const projects = [...byKey.values()];
  // Two projects of the same name on different machines say which is which.
  const names = new Map();
  for (const project of projects) names.set(project.name, (names.get(project.name) || 0) + 1);
  for (const project of projects) {
    project.label = project.owner ? `${project.name} (${project.owner})`
      : names.get(project.name) > 1 && project.machine ? `${project.name} (${project.machine})` : project.name;
    project.sessions.sort((a, b) => (a.endedAt ? 1 : 0) - (b.endedAt ? 1 : 0) || (b.lastSeen ?? 0) - (a.lastSeen ?? 0));
  }
  return projects.sort((a, b) => a.label.localeCompare(b.label));
}

// Each project keeps a colour of its own: chosen from its name, and moved on
// to the next free one when two projects would share it.
const COLORS = 12;

const colorByKey = new Map();

function hashOf(text) {
  let hash = 5381;
  for (const char of text) hash = ((hash * 33) ^ char.codePointAt(0)) >>> 0;
  return hash;
}

export function assignColors(projects) {
  colorByKey.clear();
  const taken = new Set();
  for (const project of [...projects].sort((a, b) => a.key.localeCompare(b.key))) {
    let color = hashOf(project.name) % COLORS;
    for (let tries = 0; taken.has(color) && tries < COLORS; tries += 1) color = (color + 1) % COLORS;
    taken.add(color);
    colorByKey.set(project.key, color);
  }
}

export const colorOf = key => colorByKey.get(key) ?? hashOf(key) % COLORS;

export function projectPill(project) {
  return el('span', { class: `project-pill pc-${colorOf(project.key)}`, title: project.root, text: project.label || project.name });
}

export const isMovedOn = item => item.status === 'assumed';
export const isDeferred = item => (item.meta || {}).isDeferred === true;

function searchable(target, item) {
  const content = item.content || {};
  const meta = item.meta || {};
  const options = (Array.isArray(content.options) ? content.options : []).map(optionLabel);
  const steps = (Array.isArray(content.steps) ? content.steps : []).map(asText);
  return [item.id, item.title, content.context, content.check, meta.recommend, meta.assumption, meta.blocks, meta.group,
    target.name, projectOf(target).name, ...options, ...steps].map(asText).join('\n').toLowerCase();
}

// `isAnyMoved` leaves out the switch that hides what Claude moved on from.
export function passes(target, item, isAnyMoved = false) {
  const view = state.view;
  if (view.kind !== 'all' && item.kind !== view.kind) return false;
  if (view.hideMoved && !isAnyMoved && isMovedOn(item)) return false;
  if (view.hideDeferred && isDeferred(item)) return false;
  const words = view.search.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length) {
    const text = searchable(target, item);
    if (!words.every(word => text.includes(word))) return false;
  }
  return true;
}

// A project's own page is an address, so it can be bookmarked and shared:
// /docket?project=<machine>|<folder>.
export function showProject(key) {
  state.view.project = key;
  const address = new URL(location.href);
  if (key) address.searchParams.set('project', key.replace('\u0001', '|'));
  else address.searchParams.delete('project');
  history.pushState(null, '', address.pathname + address.search);
  window.scrollTo(0, 0);
  render();
}

export function readProjectFromAddress() {
  const given = new URLSearchParams(location.search).get('project');
  state.view.project = given ? given.replace('|', '\u0001') : null;
}

const VIEW_STORE = 'docket.view';

export function saveView() {
  const { kind, hideMoved, hideDeferred, openAll, order } = state.view;
  try {
    localStorage.setItem(VIEW_STORE, JSON.stringify({ kind, hideMoved, hideDeferred, openAll, order }));
  } catch {
    // Kept for this visit only.
  }
}

export function loadView() {
  try {
    const kept = JSON.parse(localStorage.getItem(VIEW_STORE) || '{}');
    if (['all', 'question', 'task'].includes(kept.kind)) state.view.kind = kept.kind;
    if (typeof kept.hideMoved === 'boolean') state.view.hideMoved = kept.hideMoved;
    if (typeof kept.hideDeferred === 'boolean') state.view.hideDeferred = kept.hideDeferred;
    if (typeof kept.openAll === 'boolean') state.view.openAll = kept.openAll;
    if (['newest', 'urgent', 'project'].includes(kept.order)) state.view.order = kept.order;
  } catch {
    // Defaults, then.
  }
  $('hide-moved').checked = state.view.hideMoved;
  $('hide-deferred').checked = state.view.hideDeferred;
  $('open-all').checked = state.view.openAll;
}
