// Docket: what waits for a person, and their answers. A client of Eponine like
// any other: it reads and answers through the server's /v1 calls alone.
//
// On a wide screen it is a desk: what to show, the queue, and what is open. On
// a narrow one it is one question at a time, with the whole list a press away.

import { connected } from '../shared/api.js';
import { $, el, fill, focusCard, keepPlace, tick } from '../shared/dom.js';
import { startPage } from '../shared/signin.js';
import { forgetFiles, offerFiles } from './files.js';
import { canUndo, open, recallUnsent, said, sendHeld, setUndo, undo } from './given.js';
import { openLinked, showLinked } from './links.js';
import { drawEntry, drawSection, drawVoting } from './list.js';
import { listen, loadAll, lookAgain } from './live.js';
import { changeNotifyText, showNotify, toggleNotify } from './notifications.js';
import { assignColors, colorOf, loadView, readProjectFromAddress, saveView, showProject } from './projects.js';
import { isNarrowed, KINDS, readQueue, sectionsOf } from './queue.js';
import { drawRail } from './rail.js';
import { nameTab } from './review.js';
import { tidyStakeholder } from './stakeholders.js';
import { drawWith, forget, keyOf, render, state, unsettled } from './state.js';
import { forgetSending } from './uploads.js';
import { dropVotes, hideVotes, readVoteFromAddress, recallVotes } from './votes.js';

const wide = matchMedia('(min-width: 60rem)');
let listed = [];     // the entries as they are listed, for J and K
let shownKey = null; // what was open when it was last drawn

function draw() {
  if (!connected()) return;
  tidyStakeholder();
  const { entries, projects } = readQueue();
  assignColors(projects);
  const { view } = state;
  state.isWide = wide.matches;

  drawRail(entries, projects);
  const sections = sectionsOf(entries);
  listed = sections.filter(one => !one.isFolded).flatMap(one => one.entries);
  state.sequence = listed.filter(one => one.needs).map(one => one.key);
  $('sessions').replaceChildren(...sections.map(one => drawSection(one, saveView)));
  $('no-match').hidden = sections.length > 0 || !isNarrowed();

  // What is open stays open, whatever the list shows, until it is gone.
  let entry = entries.find(one => one.key === view.open);
  if (!entry) {
    entry = entries.find(one => one.key === state.sequence[0]);
    view.open = entry ? entry.key : null;
  }
  const at = view.vote ? 'alone' : view.panel ? 'panel' : !state.isWide && view.isAll ? 'all' : 'one';
  const isOne = at === 'one';
  document.body.dataset.size = state.isWide ? 'desk' : 'phone';
  document.body.dataset.at = at;
  document.body.className = isOne && entry ? `pc-${colorOf(entry.project.key)}` : '';
  $('voting').hidden = at !== 'alone';
  fill($('voting'), ...(at === 'alone' ? drawVoting() : []));
  if (at !== 'alone') nameTab(null);
  $('reading').hidden = !isOne || !entry;
  const cameUp = isOne && entry && entry.key !== shownKey;
  const card = isOne && entry ? drawEntry(entry) : null;
  if (card && cameUp) card.classList.add('came-up');
  const hasNext = card && !state.isWide && !entry.needs && state.sequence.length > 0;
  fill($('reading'), card, hasNext ? nextButton() : null);
  shownKey = isOne && entry ? entry.key : null;
  $('empty').hidden = !isOne || Boolean(entry);
  $('settings').hidden = view.panel !== 'settings' || at !== 'panel';
  $('project-head').hidden = view.panel !== 'project' || at !== 'panel';
  $('open-settings').setAttribute('aria-pressed', String(at === 'panel' && view.panel === 'settings'));
  drawTop(at, entries, projects);
  drawToast(shownKey);

  // The bar around the page takes its colour, where the browser lets it.
  document.querySelector('meta[name="theme-color"]').setAttribute('content', getComputedStyle(document.body).getPropertyValue('--card').trim());
  forgetGone();
}

const nextButton = () => el('button', { type: 'button', class: 'main next', text: 'Go on to the next one', 'data-focus': 'next',
  onclick: () => { open(state.sequence[0]); window.scrollTo(0, 0); } });

// On a phone: how far along, and the way to the list and back.
function drawTop(at, entries, projects) {
  const { view, sequence } = state;
  const now = sequence.indexOf(view.open);
  const most = 24;
  const done = Math.min(state.answered, most / 2);
  $('marks').replaceChildren(...Array.from({ length: done }, () => el('span', { class: 'mark-done' })),
    ...sequence.slice(0, most - done).map((_, index) => el('span', { class: index === now ? 'mark-now' : '' })));
  $('see-all').textContent = at === 'one' ? (sequence.length ? `See all ${sequence.length}` : 'See all') : at === 'all' ? 'One at a time' : 'Done';
  $('narrowed').hidden = at !== 'one' || state.isWide || !isNarrowed();
  const project = projects.find(one => one.key === view.project);
  $('narrowed-to').textContent = `Showing only: ${[project && project.label, view.kind === 'all' ? null : KINDS[view.kind][0], view.search.trim() ? `"${view.search.trim()}"` : null].filter(Boolean).join(', ')}`;
  const count = section => entries.filter(one => one.section === section).length;
  $('besides').textContent = [[count('sent'), 'on the way to Claude'], [count('chosen'), 'Claude chose for itself'], [count('aside'), 'set aside']]
    .filter(([many]) => many).map(([many, words]) => `${many} ${words}`).join(', ');
}

// The answer just given, while it can be undone; or one that did not go. A
// question still on screen says it itself.
function drawToast(onScreen) {
  const { notSent } = state;
  const held = state.held && state.held.key !== onScreen ? state.held : null;
  const name = key => key.split('/')[1];
  $('toast').hidden = !held && !notSent;
  $('toast').classList.toggle('bad', !held && Boolean(notSent));
  const words = held ? `${name(held.key)}: ${said(held)}` : notSent ? `${name(notSent)} was not sent` : '';
  if ($('toast').dataset.words === words) return;
  $('toast').dataset.words = words;
  $('toast').replaceChildren(...(words ? [el('span', { text: words }), el('button', { type: 'button', 'data-focus': 'toast', text: held ? 'Undo' : 'Look at it',
    onclick: () => { const { key } = held || { key: notSent }; if (held) undo(); else open(key); focusCard(key); } })] : []));
}

function forgetGone() {
  const live = new Set([...state.targets.values()].flatMap(target => [...(target.items || []), ...(target.decided || [])].map(item => keyOf(target.id, item.id))));
  for (const key of state.cards.keys()) if (!live.has(key)) state.cards.delete(key);
  // What was being written stays a while, in case the item comes back.
  for (const [key, draft] of state.drafts) if (!live.has(key)) draft.isGone = true;
  if (state.notSent && (!live.has(state.notSent) || unsettled(state.latest.get(state.notSent)))) state.notSent = null;
}

function closed() {
  forget();
  forgetFiles();
  forgetSending();
  hideVotes();
  shownKey = null;
  listed = [];
  document.body.dataset.at = 'out';
  document.body.className = '';
  $('search').value = '';
  $('narrowed-to').textContent = '';
  for (const id of ['voting', 'sessions', 'reading', 'project-head', 'project-chips', 'about-project', 'views', 'toast', 'marks']) $(id).replaceChildren();
  delete $('toast').dataset.words;
  for (const id of ['voting', 'reading', 'project-head', 'settings', 'no-match', 'empty', 'notify', 'narrowed', 'about-project', 'projects', 'toast']) $(id).hidden = true;
}

const changed = change => { change(); saveView(); render(); };

function showEverything() {
  Object.assign(state.view, { kind: 'all', search: '' });
  $('search').value = '';
  saveView();
  showProject(null);
}

function step(by) {
  const at = listed.findIndex(one => one.key === state.view.open);
  const next = listed[at < 0 ? 0 : at + by];
  if (!next) return;
  open(next.key);
  window.scrollTo(0, 0);
  focusCard(next.question ? next.id : next.key);
  const row = document.querySelector('.item-row[aria-current]');
  if (row) row.scrollIntoView({ block: 'nearest' });
}

const USES_KEYS = 'docket.keys';

function pressed(event) {
  if (event.key === 'Escape' && state.view.panel) {
    state.view.panel = null;
    render();
    return;
  }
  const isWriting = event.target.closest && event.target.closest('textarea, select, input:not([type="checkbox"]), audio, video');
  if (!state.usesKeys || !state.isWide || document.body.dataset.at !== 'one' || isWriting || event.repeat || event.ctrlKey || event.metaKey || event.altKey) return;
  if (/^[1-9]$/.test(event.key)) {
    const option = document.querySelectorAll('#reading .item .option')[Number(event.key) - 1];
    if (option) option.click();
  } else if (event.key.toLowerCase() === 'j') step(1);
  else if (event.key.toLowerCase() === 'k') step(-1);
}

function controls() {
  let typing = null;
  $('search').addEventListener('input', event => {
    state.view.search = event.target.value;
    clearTimeout(typing);
    typing = setTimeout(render, 120);
  });
  $('reload').addEventListener('click', () => location.reload());
  $('clear-filters').addEventListener('click', () => showEverything());
  $('widen').addEventListener('click', () => showEverything());
  $('open-settings').addEventListener('click', () => { state.view.panel = state.view.panel === 'settings' ? null : 'settings'; render(); window.scrollTo(0, 0); });
  $('see-all').addEventListener('click', () => {
    if (state.view.panel) state.view.panel = null;
    else state.view.isAll = !state.view.isAll;
    render();
    window.scrollTo(0, 0);
  });
  $('order').value = state.view.order;
  $('order').addEventListener('change', event => changed(() => { state.view.order = event.target.value; }));
  $('can-undo').checked = canUndo();
  $('can-undo').addEventListener('change', event => setUndo(event.target.checked));
  try {
    state.usesKeys = localStorage.getItem(USES_KEYS) !== 'no';
  } catch {
    // On, then.
  }
  $('uses-keys').checked = state.usesKeys;
  $('uses-keys').addEventListener('change', event => {
    state.usesKeys = event.target.checked;
    try {
      localStorage.setItem(USES_KEYS, state.usesKeys ? 'yes' : 'no');
    } catch {
      // For this visit only.
    }
    render();
  });
  document.addEventListener('keydown', pressed);
  $('notify-toggle').addEventListener('click', () => toggleNotify());
  $('notify-text').addEventListener('change', () => changeNotifyText());
  $('notify-at').addEventListener('change', () => changeNotifyText());
  wide.addEventListener('change', () => render());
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
  left: () => { dropVotes(); return sendHeld(); },
  knowsWho: () => { recallVotes(); recallUnsent(); render(); showNotify(); offerFiles(); },
  cannotLoad: 'This key cannot see a docket. Use a client key with the see scope (and answer, to answer).',
});
