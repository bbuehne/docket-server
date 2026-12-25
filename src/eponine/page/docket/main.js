// Docket: what waits for a person, and their answers. A client of Eponine like
// any other: it reads and answers through the server's /v1 calls alone.

import { connected } from '../shared/api.js';
import { $, fill, keepPlace, tick } from '../shared/dom.js';
import { startPage } from '../shared/signin.js';
import { forgetFiles, offerFiles } from './files.js';
import { clearMovedOn, drawFilters } from './filters.js';
import { openLinked, showLinked } from './links.js';
import { drawHeld, drawNewest, drawProject, drawUrgent, drawVoting, shownWords } from './list.js';
import { listen, loadAll, lookAgain } from './live.js';
import { changeNotifyText, showNotify, toggleNotify } from './notifications.js';
import { assignColors, groupByProject, loadView, passes, projectOf, readProjectFromAddress, saveView, showProject } from './projects.js';
import { drawStakeholder } from './stakeholders.js';
import { forgetSending } from './uploads.js';
import { drawWith, forget, keyOf, render, state } from './state.js';
import { nameTab } from './review.js';
import { dropVotes, hideVotes, readVoteFromAddress, recallVotes } from './votes.js';

function draw() {
  if (!connected()) return;
  const withItems = [...state.targets.values()]
    .filter(target => Array.isArray(target.items) && target.items.length > 0);
  const projects = groupByProject(withItems);
  assignColors(projects);

  const view = state.view;
  const inView = project => !view.project || project.key === view.project;
  const review = state.review.filter(response => {
    const target = state.targets.get(response.target);
    return !view.project || (target && projectOf(target).key === view.project);
  });
  $('review').hidden = review.length === 0;
  $('review-list').replaceChildren(...review.map(drawHeld));
  drawStakeholder();

  drawFilters(projects);
  const shown = projects.filter(inView).map(project => ({ ...project, sessions: project.sessions
    .map(target => ({ target, items: target.items.filter(item => passes(target, item)) }))
    .filter(one => one.items.length > 0) }))
    .filter(project => project.sessions.length > 0);
  // On a vote's own page the rest is put away, not drawn a second time.
  document.querySelector('main').classList.toggle('alone', Boolean(view.vote));
  $('voting').hidden = !view.vote;
  fill($('voting'), ...(view.vote ? drawVoting() : []));
  if (!view.vote) nameTab(null);
  $('sessions').replaceChildren(...(view.vote ? [] : view.order === 'project' ? shown.map(drawProject)
    : view.order === 'urgent' ? drawUrgent(shown) : drawNewest(shown)));
  $('shown').textContent = shownWords(shown, projects.filter(inView));
  $('order').hidden = shown.length === 0;
  const anything = withItems.length > 0 || state.review.length > 0 || state.stakeholder.length > 0;
  $('empty').hidden = anything;
  $('no-match').hidden = withItems.length === 0 || shown.length > 0 || review.length > 0;
  $('filters').hidden = withItems.length === 0;

  const live = new Set(withItems.flatMap(target => target.items.map(item => keyOf(target.id, item.id))));
  for (const key of state.cards.keys()) if (!live.has(key)) state.cards.delete(key);
  // What was being written stays a while, in case the item comes back.
  for (const [key, draft] of state.drafts) if (!live.has(key)) draft.isGone = true;
}

function closed() {
  forget();
  forgetFiles();
  forgetSending();
  hideVotes();
  document.querySelector('main').classList.remove('alone');
  $('search').value = '';
  for (const id of ['voting', 'sessions', 'review-list', 'stakeholder-list', 'project-head', 'project-chips']) $(id).replaceChildren();
  for (const id of ['voting', 'review', 'stakeholder', 'filters', 'project-head', 'no-match', 'empty', 'notify', 'order']) $(id).hidden = true;
}

function controls() {
  let typing = null;
  $('search').addEventListener('input', event => {
    state.view.search = event.target.value;
    clearTimeout(typing);
    typing = setTimeout(render, 120);
  });
  for (const button of document.querySelectorAll('[data-kind]')) {
    button.addEventListener('click', () => { state.view.kind = button.dataset.kind; saveView(); render(); });
  }
  for (const button of document.querySelectorAll('[data-order]')) {
    button.addEventListener('click', () => { state.view.order = button.dataset.order; saveView(); render(); });
  }
  $('hide-moved').addEventListener('change', event => { state.view.hideMoved = event.target.checked; saveView(); render(); });
  $('hide-deferred').addEventListener('change', event => { state.view.hideDeferred = event.target.checked; saveView(); render(); });
  $('open-all').addEventListener('change', event => { state.view.openAll = event.target.checked; saveView(); render(); });
  $('reload').addEventListener('click', () => location.reload());
  $('clear-moved').addEventListener('click', () => clearMovedOn());
  $('more-filters').addEventListener('click', () => {
    $('more').hidden = !$('more').hidden;
    render();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !$('more').hidden) {
      $('more').hidden = true;
      render();
      $('more-filters').focus();
    }
  });
  $('clear-filters').addEventListener('click', () => {
    state.view = { ...state.view, kind: 'all', search: '', hideMoved: false, hideDeferred: false };
    $('search').value = '';
    $('hide-moved').checked = false;
    $('hide-deferred').checked = false;
    saveView();
    showProject(null);
  });
  $('notify-toggle').addEventListener('click', () => toggleNotify());
  $('notify-text').addEventListener('change', () => changeNotifyText());
  $('notify-at').addEventListener('change', () => changeNotifyText());
}

// What the address asks for: one project, or what a notification was about.
function addresses() {
  readProjectFromAddress();
  readVoteFromAddress();
  openLinked(location.hash);
  window.addEventListener('popstate', () => { readProjectFromAddress(); readVoteFromAddress(); render(); });
  window.addEventListener('hashchange', () => { openLinked(location.hash); render(); });
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('message', event => {
      if (event.data && typeof event.data.open === 'string') {
        openLinked(event.data.open);
        render();
      }
    });
    navigator.serviceWorker.startMessages();
  }
}

drawWith(() => {
  // Drawing again would take a video out of full screen: it waits till then.
  if (document.fullscreenElement) return;
  keepPlace(draw);
  tick();
  showLinked();
});
document.addEventListener('fullscreenchange', () => render());
loadView();
controls();
addresses();
// Times like "5 min ago" move on even when nothing else does.
setInterval(render, 60000);
window.addEventListener('online', () => lookAgain());
document.addEventListener('visibilitychange', () => { if (!document.hidden) lookAgain(); });
startPage({
  title: 'Docket',
  load: loadAll,
  opened: () => listen(),
  closed,
  left: () => dropVotes(),
  knowsWho: () => { recallVotes(); render(); showNotify(); offerFiles(); },
  cannotLoad: 'This key cannot see a docket. Use a client key with the see scope (and answer, to answer).',
});
