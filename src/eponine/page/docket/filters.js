// The strip of filters, and the chosen project's own heading.

import { $, el } from '../shared/dom.js';
import { respond } from './items.js';
import { colorOf, isDeferred, isMovedOn, passes, projectOf, showProject } from './projects.js';
import { drawSharing, toggleMute } from './sharing.js';
import { keyOf, state, unsettled } from './state.js';

// The bar of filters: each project as a chip with how many of its items pass
// the other filters; the counts beside the switches say what they hide.
// What "Clear all moved-on" clears: every item Claude moved on from that the
// project, the search and the other filters leave, and has nothing on its way.
const clearable = (target, item) => isMovedOn(item) && passes(target, item, true)
  && (!state.view.project || projectOf(target).key === state.view.project)
  && !unsettled(state.latest.get(keyOf(target.id, item.id)));

// Each is its own response, signed like any other.
export async function clearMovedOn() {
  const view = state.view;
  const due = [...state.targets.values()].flatMap(target => (target.items || [])
    .filter(item => clearable(target, item)).map(item => [target, item]));
  if (!due.length) return;
  const where = view.project ? ` in ${projectOf(due[0][0]).label}` : '';
  if (!window.confirm(`Clear ${due.length} item${due.length === 1 ? '' : 's'} Claude moved on from${where}? Each session keeps what it went with.`)) return;
  for (const [target, item] of due) await respond(target, item, 'keep', {});
}

export function drawFilters(projects) {
  const view = state.view;
  const all = projects.flatMap(project => project.sessions.flatMap(target => target.items.map(item => [target, item])));
  const counted = (target, item) => {
    if (view.kind !== 'all' && item.kind !== view.kind) return false;
    return passes(target, item);
  };
  const countFor = project => project.sessions.reduce((sum, target) => sum + target.items.filter(item => counted(target, item)).length, 0);
  const movedOn = all.filter(([target, item]) => clearable(target, item)).length;
  $('moved-count').textContent = `(${all.filter(([, item]) => isMovedOn(item)).length})`;
  $('clear-moved').hidden = movedOn === 0;
  $('clear-moved').textContent = `Clear all moved-on (${movedOn})`;
  $('deferred-count').textContent = `(${all.filter(([, item]) => isDeferred(item)).length})`;
  for (const button of document.querySelectorAll('[data-kind]')) {
    button.setAttribute('aria-pressed', String(button.dataset.kind === view.kind));
  }
  for (const button of document.querySelectorAll('[data-order]')) {
    button.setAttribute('aria-pressed', String(button.dataset.order === view.order));
  }
  // The slim strip's button says how many filters differ from the defaults,
  // so a filter tucked away in the closed panel is never a surprise.
  const active = [view.project, view.hideDeferred, !view.hideMoved, view.openAll].filter(Boolean).length;
  const open = !$('more').hidden;
  $('more-filters').textContent = `Filters${active ? ` (${active})` : ''} ${open ? '▴' : '▾'}`;
  $('more-filters').setAttribute('aria-expanded', String(open));
  const total = projects.reduce((sum, project) => sum + countFor(project), 0);
  const chip = (project, label, count, extra) => el('button', {
    type: 'button',
    class: `project-chip${extra}`,
    'aria-pressed': String((project ? project.key : null) === view.project),
    onclick: () => showProject(project ? project.key : null),
  }, [el('span', { text: label }), el('span', { class: 'count', text: String(count) })]);
  $('project-chips').replaceChildren(
    chip(null, 'All projects', total, ''),
    ...projects.map(project => chip(project, project.label, countFor(project), ` pc-${colorOf(project.key)}`)),
  );
  const current = projects.find(project => project.key === view.project);
  $('project-head').hidden = !current;
  const head = current ? `${current.key}|${current.label}|${current.access}|${current.muted}` : null;
  if (head === state.headFor) return;
  state.headFor = head;
  if (current) {
    $('project-head').replaceChildren(el('div', { class: `project-banner pc-${colorOf(current.key)}` }, [
      el('h2', { text: current.label }),
      el('p', { class: 'muted', text: current.owner
        ? `Shared with you by ${current.owner}${current.access === 'answer'
          ? `: you can answer${current.muted ? '. Its notifications are muted' : ''}` : ': to see, not to answer'}`
        : [current.root, current.machine].filter(Boolean).join(' · ') }),
      // Only a project you may answer notifies you, so only it can be muted.
      current.owner && current.access === 'answer'
        ? el('button', { type: 'button', class: 'quiet', 'aria-pressed': String(current.muted),
          text: current.muted ? 'Unmute notifications' : 'Mute notifications', onclick: () => toggleMute(current) })
        : null,
      el('button', { type: 'button', class: 'quiet', text: 'All projects', onclick: () => showProject(null) }),
    ]), drawSharing(current));
  }
}
