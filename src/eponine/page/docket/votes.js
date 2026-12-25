// Voting and commenting on the files a question came with: choosing one of
// them, or yes or no for each, and a comment beside each. All of it goes as one
// answer to the question, signed like any other: what was chosen as its
// choice, the rest as its words. Until then it is kept in this browser.

import { session } from '../shared/api.js';
import { asText, el } from '../shared/dom.js';
import { filesOf } from './files.js';
import { madePageOf } from './made.js';
import { keyOf, state } from './state.js';

// With more files than this, voting has a page of its own.
const INSIDE = 3;
// The longest answer a session takes.
const LONGEST = 4000;
const STORE = 'docket.votes';
const KEPT_FOR = 30 * 86400000;

// How a question asks for votes, in its `content.files`: `vote` is `one` or
// `each`, and `comments` is true for a comment box beside each file.
export function voteOf(item) {
  const files = (item.content || {}).files;
  if (item.kind !== 'question' || !filesOf(item).length) return null;
  const vote = ['one', 'each'].includes(files.vote) ? files.vote : null;
  const comments = files.comments === true;
  return vote || comments ? { vote, comments } : null;
}

// Nor does a page the tool made fit inside a question.
export const hasOwnPage = item => Boolean(madePageOf(item)) || (Boolean(voteOf(item)) && filesOf(item).length > INSIDE);

const KINDS = { image: 'pictures', audio: 'recordings', video: 'videos', application: 'documents' };

// Why the files aren't in the list, and what the button that leads to them says.
export function ownPageWords(item, isOpen) {
  const { vote, comments } = voteOf(item) || {};
  if (madePageOf(item)) {
    return { why: 'Claude made a page for this. It opens on its own.', open: `Open the page${isOpen && vote ? ' to vote' : ''}` };
  }
  const kinds = new Set(filesOf(item).map(one => KINDS[asText(one.type).split('/')[0]] || 'files'));
  const files = `${filesOf(item).length} ${kinds.size === 1 ? [...kinds][0] : 'files'}`;
  const ways = [{ one: 'choose one', each: 'say yes or no to each' }[vote], comments ? 'comment on each' : null].filter(Boolean);
  return {
    why: `The ${files} are on a page of their own, to keep this list short.${isOpen ? ` There you can ${ways.join(' and ')}.` : ''}`,
    open: `Open the ${files}${isOpen ? ` to ${vote ? 'vote' : 'comment'}` : ''}`,
  };
}

const optionsOf = item => (Array.isArray(item.content.options) ? item.content.options : [])
  .map(one => asText(one && typeof one === 'object' ? (one.label ?? one.text) : one)).filter(Boolean);

// -- what has been voted and written, and not sent -------------------------------

const drafts = new Map();   // "target/item" -> { asked, chosen, picks, votes, comments, overall, at }
const forms = new Map();    // "target/item" -> the controls, kept across renders

// Only this one: another tab may be keeping others.
function save(key) {
  try {
    if (!session.me) return;
    const kept = JSON.parse(localStorage.getItem(STORE) || 'null');
    const all = new Map(kept && kept.who === session.me ? kept.drafts : []);
    if (drafts.has(key)) all.set(key, drafts.get(key));
    else all.delete(key);
    localStorage.setItem(STORE, JSON.stringify({ who: session.me, drafts: [...all] }));
  } catch {
    // Kept for this visit only.
  }
}

// Read once it is known who is signed in: someone else's are not theirs to see.
export function recallVotes() {
  try {
    const kept = JSON.parse(localStorage.getItem(STORE) || 'null');
    if (!kept) return;
    if (kept.who !== session.me) {
      localStorage.removeItem(STORE);
      return;
    }
    for (const [key, draft] of kept.drafts) {
      if (!drafts.has(key) && draft.at > Date.now() - KEPT_FOR) {
        drafts.set(key, draft);
        forms.delete(key);
        state.cards.delete(key);   // drawn without it, a moment ago
        if (key.startsWith('s/')) state.stakeholderCards.delete(Number(key.slice(2)));
      }
    }
  } catch {
    // None, then.
  }
}

// Out of sight when nobody is signed in. What wasn't sent is there again when
// the same person is, as after a lost connection.
export function hideVotes() {
  drafts.clear();
  forms.clear();
}

export function dropVotes() {
  hideVotes();
  try {
    localStorage.removeItem(STORE);
  } catch {
    // Nothing was kept then.
  }
}

export function sentVotes(key) {
  drafts.delete(key);
  forms.delete(key);
  save(key);
}

// -- the answer they make ------------------------------------------------------------

function answerOf(item, draft) {
  const { vote } = voteOf(item);
  const labels = filesOf(item).map((one, number) => asText(one.label) || `File ${number + 1}`);
  const named = number => (labels.indexOf(labels[number]) === labels.lastIndexOf(labels[number]) ? labels[number]
    : `${labels[number]} (file ${number + 1})`);
  const lines = [];
  let choices = [];
  if (vote === 'one') {
    const { chosen } = draft;
    const label = typeof chosen === 'number' ? named(chosen) : chosen;
    // A choice must be one the question offers; else it is said in words.
    if (label && optionsOf(item).includes(label)) choices = [label];
    else lines.push(label ? `Chose: ${label}` : 'Chose none of them.');
  } else choices = optionsOf(item).filter(one => draft.picks.includes(one));
  labels.forEach((_, number) => {
    const comment = asText(draft.comments[number]).trim();
    const voted = { yes: 'yes', no: 'no' }[draft.votes[number]] || 'no vote';
    if (vote === 'each') lines.push(`${named(number)}: ${voted}${comment ? `. ${comment}` : ''}`);
    else if (comment) lines.push(`About ${named(number)}: ${comment}`);
  });
  const overall = draft.overall.trim();
  if (overall) lines.push(vote || lines.length ? `About all of them: ${overall}` : overall);
  return { choices, text: lines.join('\n') };
}

// The same for a stakeholder question, where each file's vote is kept apart.
function votesOf(item, draft) {
  const { vote } = voteOf(item);
  const votes = filesOf(item).map((_, file) => ({ file, comment: asText(draft.comments[file]).trim(),
    vote: vote === 'one' ? (draft.chosen === file ? 'yes' : null) : draft.votes[file] || null }));
  const choice = vote === 'one' ? (typeof draft.chosen === 'string' ? draft.chosen : null) : draft.picks[0] ?? null;
  return { choice, text: draft.overall.trim(), votes: votes.filter(one => one.vote || one.comment) };
}

// What was sent before, to be changed.
function draftOf(item, given) {
  const { vote } = voteOf(item);
  const draft = { chosen: null, picks: [], votes: {}, comments: {}, overall: given.text };
  if (vote === 'one') draft.chosen = given.choice;
  else if (given.choice) draft.picks = [given.choice];
  for (const one of given.votes) {
    if (one.comment) draft.comments[one.file] = one.comment;
    if (one.vote && vote === 'one') draft.chosen = one.file;
    else if (one.vote) draft.votes[one.file] = one.vote;
  }
  return draft;
}

const commentCount = draft => Object.values(draft.comments).filter(one => one.trim()).length;
const isEmpty = draft => draft.chosen === null && !draft.picks.length && !Object.keys(draft.votes).length && !commentCount(draft) && !draft.overall.trim();

function summary(item, draft) {
  const { vote } = voteOf(item);
  const files = filesOf(item);
  const comments = commentCount(draft);
  const said = [];
  if (vote === 'one') {
    said.push(draft.chosen === null ? 'Nothing chosen yet'
      : `You chose ${typeof draft.chosen === 'number' ? asText(files[draft.chosen].label) : draft.chosen}`);
  } else if (vote === 'each') {
    const count = which => Object.values(draft.votes).filter(one => one === which).length;
    const [yes, no] = [count('yes'), count('no')];
    said.push(`${yes} yes`, `${no} no`);
    if (yes + no < files.length) said.push(`${files.length - yes - no} without a vote`);
  }
  if (draft.picks.length) said.push(`You chose ${optionsOf(item).filter(one => draft.picks.includes(one)).join(', ')}`);
  if (comments) said.push(`${comments} comment${comments === 1 ? '' : 's'}`);
  return `${said.join(', ')}${said.length ? '. ' : ''}`;
}

// -- the controls ------------------------------------------------------------------------

function makeForm(key, item, asked, to, given) {
  // Without a draft, it shows what they sent before, if they did.
  const sent = given ? { asked, at: 0, ...draftOf(item, given) } : null;
  let draft = drafts.get(key);
  if ((!draft || draft.asked !== asked) && sent) draft = structuredClone(sent);
  else if (!draft || draft.asked !== asked) draft = { asked, chosen: null, votes: {}, comments: {}, overall: '', at: 0 };
  draft.picks ??= [];
  const { vote, comments } = voteOf(item);
  const files = filesOf(item);
  const options = optionsOf(item);
  const labels = files.map(one => asText(one.label));
  const pick = asText((item.meta || {}).recommend);
  const refreshers = [];
  const isAsSent = () => sent !== null && JSON.stringify(votesOf(item, draft)) === JSON.stringify(votesOf(item, sent));
  let isBusy = false;
  let send = () => {};

  const changed = () => {
    draft.at = Date.now();
    if (sent ? isAsSent() : isEmpty(draft)) drafts.delete(key);
    else drafts.set(key, draft);
    save(key);
    refresh();
  };
  const refresh = () => refreshers.forEach(one => one());

  // A button that is on or off, by what the draft says.
  function toggle(words, name, isOn, press) {
    const button = el('button', { type: 'button', 'data-focus': `${key}/${name}`, onclick: () => { press(); changed(); } });
    refreshers.push(() => {
      const on = isOn();
      button.className = `pick${on ? '' : ' quiet'}`;
      button.setAttribute('aria-pressed', String(on));
      button.disabled = isBusy;
      button.textContent = words(on);
    });
    return button;
  }

  function box(name, label, placeholder, read, write) {
    const area = el('textarea', { rows: 1, placeholder, 'aria-label': label, 'data-focus': `${key}/${name}`,
      oninput: event => { write(event.target.value); changed(); } });
    area.value = read();
    refreshers.push(() => { area.disabled = isBusy; });
    return area;
  }

  const beside = files.map((_, number) => el('div', { class: 'vote' }, [
    vote === 'one' ? el('div', { class: 'row' }, toggle(
      on => (on ? '✓ Chosen' : `Choose this one${labels[number] && labels[number] === pick ? ' (Claude\'s pick)' : ''}`),
      `choose/${number}`, () => draft.chosen === number, () => { draft.chosen = draft.chosen === number ? null : number; })) : null,
    vote === 'each' ? el('div', { class: 'row' }, ['yes', 'no'].map(which => toggle(
      () => (which === 'yes' ? 'Yes' : 'No'), `${which}/${number}`, () => draft.votes[number] === which,
      () => { if (draft.votes[number] === which) delete draft.votes[number]; else draft.votes[number] = which; }))) : null,
    comments ? box(`comment/${number}`, `Comment on ${labels[number]}`, 'Comment (optional)',
      () => draft.comments[number] || '', text => { draft.comments[number] = text; }) : null,
  ]));

  // What the question offers besides its files: "None of these", say. Without
  // a choice of file to make, its options are what they are on any question.
  const others = vote === 'one' ? options.filter(one => !labels.includes(one)) : options;
  const isPicked = one => (vote === 'one' ? draft.chosen === one : draft.picks.includes(one));
  function choose(one) {
    const picked = isPicked(one);
    if (vote === 'one') draft.chosen = picked ? null : one;
    else if (picked) draft.picks = draft.picks.filter(other => other !== one);
    else draft.picks = item.content.isMulti === true ? [...draft.picks, one] : [one];
  }
  const words = el('p', { class: 'muted', role: 'status' });
  const button = el('button', { type: 'button', class: 'send-votes', text: sent ? 'Change my answer' : `Send to ${to}`, 'data-focus': `${key}/send`,
    onclick: () => send(answerOf(item, draft), votesOf(item, draft)) });
  refreshers.push(() => {
    const over = answerOf(item, draft).text.length - LONGEST;
    words.textContent = over > 0 ? `Too long to send, by ${over} character${over === 1 ? '' : 's'}.` :
      summary(item, draft) + (isAsSent() ? `This is what you sent. You can change it until ${to} closes the question.`
        : sent ? 'The change is not sent until you press the button.' : 'Nothing is sent until you press Send.');
    button.disabled = isBusy || over > 0 || isEmpty(draft) || isAsSent();
  });
  const end = el('div', { class: 'vote-end' }, [
    others.length ? el('div', { class: 'row' }, others.map((one, index) => toggle(
      on => `${on ? '✓ ' : ''}${one}${one === pick ? ' (Claude\'s pick)' : ''}`, `other/${index}`, () => isPicked(one), () => choose(one)))) : null,
    box('overall', 'About all of them', 'Anything about all of them (optional)', () => draft.overall, text => { draft.overall = text; }),
    words, button,
  ]);

  return { asked, given: given && given.id, end, beside: number => beside[number],
    // `isOpen`: whether it can be voted on now, rather than only looked at.
    show(isOpen, busy, sending) {
      isBusy = busy;
      send = sending;
      for (const node of beside) node.hidden = !isOpen;
      refresh();
    } };
}

// `to`: whom it goes to; `given`: what this person answered before.
export function votingForm(target, item, to = 'Claude', given = null) {
  const key = keyOf(target.id, item.id);
  // Asked anew, a vote on what was asked before is let go.
  const asked = JSON.stringify([item.title, item.content]);
  let form = forms.get(key);
  if (!form || form.asked !== asked || form.given !== (given && given.id)) {
    form = makeForm(key, item, asked, to, given);
    forms.set(key, form);
  }
  return form;
}

// -- its own page, which is an address: /docket?vote=<session>/<item> -----------------------

export function openVoting(key, isFromLink = false) {
  state.view.vote = key;
  const address = new URL(location.href);
  if (key) address.searchParams.set('vote', key);
  else address.searchParams.delete('vote');
  // Coming from a link, Back leads to where the link was, not to the link again.
  history[isFromLink ? 'replaceState' : 'pushState'](null, '', address.pathname + address.search);
  window.scrollTo(0, 0);
}

export function readVoteFromAddress() {
  const given = new URLSearchParams(location.search).get('vote');
  state.view.vote = given && /^[\w-]+\/[\w:.-]+$/.test(given) ? given : null;
}
