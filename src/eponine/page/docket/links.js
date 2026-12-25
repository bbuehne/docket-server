import { $ } from '../shared/dom.js';
import { passes, projectOf } from './projects.js';
import { asItem } from './stakeholders.js';
import { keyOf, render, state } from './state.js';
import { hasOwnPage, openVoting } from './votes.js';

// A notification or a notice names what it is about in the address: #s12 for a
// stakeholder question, #i/<session>/<item> for an item. That opens it, once it
// has been read from the server, and past any filter that would hide it.
export function openLinked(hash) {
  state.linked = /^#(s\d+|i\/[\w-]+\/[\w:.-]+)$/.test(hash) ? hash.slice(1) : null;
}

export function showLinked() {
  if (!state.linked) return;
  const [kind, session, id] = state.linked.split('/');
  if (kind !== 'i') {
    const question = document.getElementById(kind);
    const about = state.stakeholder.find(one => `s${one.id}` === kind);
    if (about && about.files && (about.state === 'decided' || hasOwnPage(asItem(about)))) {
      state.linked = null;
      openVoting(`s/${about.id}`, true);
      render();
      return;
    }
    if (!question) return;
    state.linked = null;
    // A decided one is in a list that is closed until it is asked for.
    const list = question.closest('details');
    if (list) {
      list.open = true;
      state.decidedOpen = true;
    }
    question.scrollIntoView({ block: 'start' });
    return;
  }
  const target = state.targets.get(session);
  const item = target && (target.items || []).find(one => one.id === id);
  if (!item) return;
  state.linked = null;
  if (hasOwnPage(item)) {
    openVoting(keyOf(session, id), true);
    render();
    return;
  }
  // Another one's page may be open.
  if (state.view.vote) openVoting(null, true);
  const hidden = !passes(target, item) || (state.view.project && projectOf(target).key !== state.view.project);
  if (hidden) {
    // For now only: what the person chose to see is not forgotten.
    state.view = { ...state.view, project: null, kind: 'all', search: '', hideMoved: false, hideDeferred: false };
    $('search').value = '';
    $('hide-moved').checked = false;
    $('hide-deferred').checked = false;
  }
  const key = keyOf(session, id);
  state.opened.add(key);
  render();
  const card = document.querySelector(`[data-key="${CSS.escape(key)}"]`);
  if (card) card.scrollIntoView({ block: 'start' });
}
