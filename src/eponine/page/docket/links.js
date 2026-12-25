import { open } from './given.js';
import { asItem } from './stakeholders.js';
import { keyOf, render, state } from './state.js';
import { hasOwnPage, openVoting } from './votes.js';

// A notification or a notice names what it is about in the address: #s12 for a
// stakeholder question, #i/<session>/<item> for an item. That opens it, once it
// has been read from the server, whatever the list is showing.
export function openLinked(hash) {
  state.linked = /^#(s\d+|i\/[\w-]+\/[\w:.-]+)$/.test(hash) ? hash.slice(1) : null;
}

export function showLinked() {
  if (!state.linked) return;
  const [kind, session, id] = state.linked.split('/');
  const target = state.targets.get(session);
  const about = kind === 'i' ? target && (target.items || []).find(one => one.id === id)
    : state.stakeholder.find(one => `s${one.id}` === kind);
  if (!about) return;
  state.linked = null;
  const key = kind === 'i' ? keyOf(session, id) : `s/${about.id}`;
  if (kind === 'i' ? hasOwnPage(about) : about.files && (about.state === 'decided' || hasOwnPage(asItem(about)))) {
    openVoting(key, true);
    render();
    return;
  }
  // Another one's page may be open.
  if (state.view.vote) openVoting(null, true);
  open(key);
  window.scrollTo(0, 0);
}
