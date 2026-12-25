// What to show: everything, one kind, or one project; and a project's own page.

import { $, el, fill } from '../shared/dom.js';
import { respond } from './given.js';
import { colorOf, saveView, showProject } from './projects.js';
import { KINDS } from './queue.js';
import { drawSharing, toggleMute } from './sharing.js';
import { render, state, unsettled } from './state.js';

// Each is its own response, signed like any other.
export async function keepChosen(entries) {
  const due = entries.filter(one => one.section === 'chosen' && !unsettled(state.latest.get(one.key)));
  if (!due.length) return;
  if (!window.confirm(`Keep what Claude chose for ${due.length === 1 ? 'this one' : `these ${due.length}`}, and clear ${due.length === 1 ? 'it' : 'them'} from the list?`)) return;
  for (const { target, item } of due) await respond(target, item, 'keep', {});
}

const view = (name, words, count, isOn, extra, onclick) => el('button', {
  type: 'button', class: `view${extra}`, 'aria-pressed': String(isOn), 'data-focus': `view/${name}`, onclick,
}, [el('span', { class: 'view-name', text: words }), el('span', { class: 'count', text: String(count) })]);

export function drawRail(entries, projects) {
  const waiting = entries.filter(one => one.needs);
  const { kind, project: chosen } = state.view;
  fill($('views'), ...Object.entries(KINDS).map(([id, [words, isOne]]) => view(id, words, waiting.filter(isOne).length,
    id === kind && (id !== 'all' || !chosen), '', () => {
      Object.assign(state.view, { kind: id, open: null, panel: null });
      saveView();
      if (id === 'all' && chosen) showProject(null);
      else render();
    })));
  $('projects').hidden = !projects.length;
  fill($('project-chips'), ...projects.map(project => view(project.key, project.label, waiting.filter(one => one.project.key === project.key).length,
    project.key === chosen, ` project-chip pc-${colorOf(project.key)}`, () => showProject(project.key === chosen ? null : project.key))));

  const current = projects.find(one => one.key === chosen);
  $('about-project').hidden = !current;
  if (current) {
    fill($('about-project'), el('span', { class: `where-from pc-${colorOf(current.key)}`, text: current.label }),
      current.sessions.length ? el('button', { type: 'button', class: 'plain', 'data-focus': 'about-project',
        text: current.owner ? 'About this project' : 'Sharing', onclick: () => { state.view.panel = 'project'; render(); window.scrollTo(0, 0); } }) : null);
  }
  drawProjectPage(current);
}

// Drawn again only when what it says changed: a share may be being typed.
function drawProjectPage(current) {
  if (!current || !current.sessions.length) {
    state.headFor = null;
    if (state.view.panel === 'project') state.view.panel = null;
    $('project-head').replaceChildren();
    return;
  }
  if (state.view.panel !== 'project') return;
  const head = `${current.key}|${current.label}|${current.access}|${current.muted}`;
  if (head === state.headFor) return;
  state.headFor = head;
  $('project-head').replaceChildren(
    el('h2', { class: 'page-title', text: current.label }),
    el('p', { class: 'muted', text: current.owner
      ? `Shared with you by ${current.owner}${current.access === 'answer'
        ? `: you can answer${current.muted ? '. Its notifications are muted' : ''}` : ': to see, not to answer'}`
      : [current.root, current.machine].filter(Boolean).join(' · ') }),
    // Only a project you may answer notifies you, so only it can be muted.
    ...(current.owner && current.access === 'answer'
      ? [el('button', { type: 'button', class: 'quiet', 'aria-pressed': String(current.muted),
        text: current.muted ? 'Unmute notifications' : 'Mute notifications', onclick: () => toggleMute(current) })] : []),
    drawSharing(current));
}
