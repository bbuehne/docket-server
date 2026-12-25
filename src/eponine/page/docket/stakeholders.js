import { call, connected, session } from '../shared/api.js';
import { $, agoNode, asText, el, fill } from '../shared/dom.js';
import { drawFiles, filesOf } from './files.js';
import { besideOwn, chose, tally } from './gathered.js';
import { aroundPlace, drawReviewed, isReviewing, nameTab, reviewLink } from './review.js';
import { render, state } from './state.js';
import { drawAdding, drawSentIn } from './uploads.js';
import { hasOwnPage, openVoting, ownPageWords, sentVotes, voteOf, votingForm } from './votes.js';
import { loadWhom, stakeholdersOf, whomLine } from './whom.js';

let asked = 0;

export async function loadStakeholder(draw) {
  asked += 1;
  const turn = asked;
  let questions;
  try {
    ({ questions } = await call('GET', '/v1/stakeholder-questions'));
  } catch {
    return;  // What was read before still shows, and is read again at the next change.
  }
  // Signed out, or asked again, while it was on its way.
  if (!connected() || turn !== asked) return;
  state.stakeholder = questions;
  if (draw) render();
  loadWhom();
}

function stakeholderInView(question) {
  const view = state.view;
  if (!view.project || !question.mine) return true;
  return `${asText(question.machine)}\u0001${asText(question.root)}`.toLowerCase() === view.project.toLowerCase();
}

export function drawStakeholder() {
  const known = state.stakeholder.filter(one => one.state !== 'withdrawn');
  for (const kept of [state.stakeholderCards, state.stakeholderDrafts, state.stakeholderErrors]) {
    for (const id of kept.keys()) if (!known.some(one => one.id === id)) kept.delete(id);
  }
  const shown = known.filter(stakeholderInView);
  const open = shown.filter(one => one.state !== 'decided');
  const decided = shown.filter(one => one.state === 'decided');
  $('stakeholder').hidden = shown.length === 0;
  // On a question's own page its card is there, and only there.
  if (state.view.vote) {
    fill($('stakeholder-list'));
    return;
  }
  fill($('stakeholder-list'),
    ...open.map(card),
    decided.length ? el('details', { open: state.decidedOpen, ontoggle: event => { state.decidedOpen = event.target.open; } }, [
      el('summary', { text: `Decided (${decided.length})`, 'data-focus': 'decided' }), ...decided.map(card)]) : null,
  );
}

// One question on a page of its own: /docket?vote=s/<id>.
export function drawStakeholderAlone(id) {
  const question = state.stakeholder.find(one => one.id === id && one.state !== 'withdrawn');
  nameTab(question);
  return [
    el('button', { type: 'button', class: 'quiet', text: '‹ Back to the docket', 'data-focus': 'voting/back',
      onclick: () => { openVoting(null); render(); } }),
    question ? card(question) : el('p', { class: 'empty', text: 'This question was withdrawn, or is not yours to see.' }),
  ];
}

// A question drawn as any other with files is: the same page, votes and players.
const HERE = { id: 's' };
const MINE = { id: 's', isMine: true };
export const asItem = question => ({ id: String(question.id), kind: 'question', title: question.title, opensWith: { question: question.id },
  content: { context: question.context, options: question.options, files: question.files || undefined }, meta: { recommend: question.recommend } });

// Its owner is told who has had it before them, not who was only sent it.
const noted = new Set();
const watcher = new IntersectionObserver(entries => {
  for (const one of entries) {
    if (!one.isIntersecting || document.hidden) continue;
    watcher.unobserve(one.target);
    const id = Number(one.target.id.slice(1));
    const who = `${session.me}/${id}`;
    if (noted.has(who)) continue;
    noted.add(who);
    call('POST', `/v1/stakeholder-questions/${id}/opened`).catch(() => { noted.delete(who); });
  }
}, { rootMargin: '-10%' });

// Its files: on a page of their own, or here if they are few. `beside` goes
// under each; `isOpen`: there is something to do there still.
function drawTheFiles(question, beside, isOpen) {
  if (!question.files) return [];
  const item = asItem(question);
  const key = `s/${question.id}`;
  if (isReviewing(key)) return [drawReviewed(question.mine ? MINE : HERE, item, beside)];
  const isElsewhere = hasOwnPage(item);
  const count = filesOf(item).length;
  const link = reviewLink(key, !isElsewhere ? 'Open on its own page' : isOpen ? ownPageWords(item, true).open
    : `Look at the ${count === 1 ? 'file' : 'files'}`, isElsewhere && isOpen, () => { openVoting(key); render(); });
  return [isElsewhere || question.state === 'decided' ? null : drawFiles(HERE, item, beside), el('div', { class: 'row' }, link)];
}

// A question is drawn again only when it changed, so what is being written
// under one stays as it is while others come and go.
function card(question) {
  const { id } = question;
  const draft = state.stakeholderDrafts.get(id);
  const signature = JSON.stringify([question, state.stakeholderBusy.has(id), state.stakeholderErrors.get(id) || null,
    draft && draft.choice !== undefined ? [draft.choice] : null, state.view.vote === `s/${id}`,
    question.state === 'draft' && question.mine ? stakeholdersOf(question) : null]);
  const kept = state.stakeholderCards.get(id);
  if (kept && kept.signature === signature) return kept.node;
  const inside = question.state === 'decided' ? drawDecided(question)
    : question.mine ? drawOwnQuestion(question) : drawTheirQuestion(question);
  const error = state.stakeholderErrors.get(id);
  const node = aroundPlace(el('article', { class: 'held stakeholder-q', id: sq(question), 'data-key': sq(question), tabindex: '-1' }, [
    ...stakeholderHead(question),
    ...inside,
    error ? el('p', { class: 'note bad', role: 'alert', text: error }) : null,
  ]));
  // With its files on a page of their own, having it in the list isn't having opened it.
  const isWhole = !question.files || !hasOwnPage(asItem(question)) || isReviewing(`s/${id}`);
  if (!question.mine && question.state === 'out' && isWhole && !noted.has(`${session.me}/${id}`)) watcher.observe(node);
  state.stakeholderCards.set(id, { signature, node });
  return node;
}

const sq = question => `s${question.id}`;

// What is being written under a question, kept apart from what the server has:
// only what the person changed is there.
function write(question, part, value) {
  const draft = state.stakeholderDrafts.get(question.id) || {};
  draft[part] = value;
  state.stakeholderDrafts.set(question.id, draft);
}

// A box that holds what the person last wrote in it, else what is there already.
function box(question, part, there, tag, label) {
  const draft = state.stakeholderDrafts.get(question.id) || {};
  const node = el(tag, { type: tag === 'input' ? 'text' : undefined, 'aria-label': label,
    'data-focus': `${sq(question)}/${part}`, oninput: event => write(question, part, event.target.value) });
  node.value = draft[part] ?? there;
  return node;
}

function button(question, name, props) {
  return el('button', { type: 'button', disabled: state.stakeholderBusy.has(question.id),
    'data-focus': `${sq(question)}/${name}`, ...props });
}

function stakeholderHead(question) {
  const facts = question.mine
    ? [question.project, question.state === 'draft' ? 'draft: not sent' : `for ${question.to.join(', ') || 'no one yet'}`]
    : [`${asText(question.project)}, from ${asText(question.owner)}`];
  return [
    el('p', { class: 'title' }, [el('span', { class: 'item-id', text: sq(question) }), asText(question.title)]),
    el('p', { class: 'muted' }, [facts.filter(Boolean).join(' · '), ' · ', agoNode(question.sentAt || question.createdAt)]),
    question.context ? el('p', { class: 'text', text: asText(question.context) }) : null,
  ];
}

// One at a time under each question: pressing twice sends once.
async function stakeholderCall(question, path, body) {
  const { id } = question;
  if (state.stakeholderBusy.has(id)) return;
  const sent = JSON.stringify(state.stakeholderDrafts.get(id));
  state.stakeholderBusy.add(id);
  state.stakeholderErrors.delete(id);
  render();
  let isDone = false;
  try {
    await call('POST', path, body);
    isDone = true;
    // What was written while it was on its way was not sent: it stays.
    if (JSON.stringify(state.stakeholderDrafts.get(id)) === sent) state.stakeholderDrafts.delete(id);
  } catch (failure) {
    if (connected()) state.stakeholderErrors.set(id, asText(failure.message));
  }
  // Refused or not, it may have changed.
  await loadStakeholder(false);
  if (isDone && body && body.votes) sentVotes(`s/${id}`);
  state.stakeholderBusy.delete(id);
  render();
}

const namesIn = text => text.split(',').map(name => name.trim()).filter(Boolean);

// Whom the draft would go to, kept in step with what is typed in its "For"
// box, and a way to add a stakeholder without leaving it.
function drawWhom(question, to) {
  const there = stakeholdersOf(question);
  if (!there) return [];
  const line = el('div', {}, whomLine(there, namesIn(to.value)));
  to.addEventListener('input', () => fill(line, whomLine(there, namesIn(to.value))));
  const name = box(question, 'add', '', 'input', 'Stakeholder to add');
  name.placeholder = 'Their name on this server';
  const add = () => name.value.trim() && addStakeholder(question, name.value.trim());
  name.addEventListener('keydown', event => { if (event.key === 'Enter') add(); });
  return [line, el('details', { open: !there.length || Boolean(name.value) }, [
    el('summary', { text: 'Add a stakeholder', 'data-focus': `${sq(question)}/adding` }),
    el('p', { class: 'hint', text: 'They will see and answer this project\'s stakeholder questions, and nothing else of yours. They need a name on this server first.' }),
    el('div', { class: 'row adding' }, [name, button(question, 'add-press', { text: 'Add', onclick: add })]),
  ])];
}

// `more`: what else they may do than answer.
async function addStakeholder(question, person, more = {}) {
  const { id } = question;
  if (state.stakeholderBusy.has(id)) return;
  state.stakeholderBusy.add(id);
  state.stakeholderErrors.delete(id);
  render();
  try {
    await call('POST', '/v1/shares', { machine: question.machine, root: question.root, person, stakeholder: true, ...more });
    const draft = state.stakeholderDrafts.get(id);
    if (draft && asText(draft.add).trim() === person) delete draft.add;
  } catch (failure) {
    if (connected()) state.stakeholderErrors.set(id, asText(failure.message));
  }
  await Promise.all([loadWhom(), loadStakeholder(false)]);
  state.stakeholderBusy.delete(id);
  render();
}

// Of a question that asks for files: who may send some, and letting others.
function drawSenders(question) {
  if (!question.wantsFiles) return [];
  const may = question.senders.filter(one => one.canUpload).map(one => one.person);
  const others = question.senders.filter(one => !one.canUpload).map(one => one.person);
  return [
    el('p', { class: may.length ? 'muted' : 'note warn', text: may.length
      ? `It asks for files. ${may.join(', ')} may send some.` : 'It asks for files, but nobody may send you any yet.' }),
    others.length ? el('div', { class: 'row' }, others.map(person => button(question, `let/${person}`, { class: 'quiet',
      text: `Let ${person} send files`, onclick: () => addStakeholder(question, person, { canUpload: true }) }))) : null,
    others.length ? el('p', { class: 'hint', text: 'This lets them send files for this whole project, until you switch it off under the project\'s sharing.' }) : null,
  ];
}

// The files someone sent, and a way to add more or take one back.
const drawOwnFiles = question => drawAdding(question, upload => button(question, `remove/${upload.id}`, { class: 'quiet', text: 'Remove',
  'aria-label': `Remove ${asText(upload.name)}`, onclick: () => window.confirm(`Remove ${asText(upload.name)}? It is deleted at once.`)
    && stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/uploads/${upload.id}/remove`) }), () => loadStakeholder(true));

const tickedOf = question => ((state.stakeholderDrafts.get(question.id) || {}).ticks || [])
  .filter(id => question.uploads.some(one => one.id === id));

function drawOwnQuestion(question) {
  const withdraw = button(question, 'withdraw', { class: 'quiet', text: 'Withdraw',
    onclick: () => window.confirm(`Withdraw ${sq(question)}?`)
      && stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/withdraw`) });
  if (question.state === 'draft') {
    const title = box(question, 'title', question.title, 'input', 'Question');
    const context = box(question, 'context', question.context, 'textarea', 'What they need to know');
    const options = box(question, 'options', question.options.join('\n'), 'textarea', 'Options, one a line');
    const to = box(question, 'to', question.to.join(', '), 'input', 'For (names, or empty for all)');
    const send = () => stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/send`, {
      title: title.value.trim(), context: context.value,
      options: options.value.split('\n').map(line => line.trim()).filter(Boolean),
      to: namesIn(to.value),
    });
    return [
      ...drawTheFiles(question, null, false),
      ...drawSenders(question),
      el('label', { class: 'field' }, ['Question', title]),
      el('label', { class: 'field' }, ['What they need to know', context]),
      el('label', { class: 'field' }, ['Options, one a line', options]),
      el('label', { class: 'field' }, ['For (names; empty for all stakeholders)', to]),
      ...drawWhom(question, to),
      el('div', { class: 'row' }, [button(question, 'send', { text: 'Send to stakeholders', onclick: send }), withdraw]),
    ];
  }
  const own = box(question, 'own', '', 'textarea', 'Your decision, in your own words');
  const note = box(question, 'note', '', 'input', 'A note to go with what you pass on (optional)');
  const passOn = (name, words, answers) => button(question, name, { class: 'quiet', text: words, onclick: () =>
    stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/pass-on`, { answers: answers.map(one => one.id), note: note.value }) });
  const pickFiles = button(question, 'pass/files', { class: 'quiet', text: 'Pass the ticked files on to Claude', disabled: !tickedOf(question).length,
    onclick: () => stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/pass-on`, { files: tickedOf(question), note: note.value }) });
  const tick = (id, isOn) => {
    write(question, 'ticks', [...tickedOf(question).filter(one => one !== id), ...(isOn ? [id] : [])]);
    pickFiles.disabled = !tickedOf(question).length;
  };
  const isVote = Boolean(question.files) && Boolean(voteOf(asItem(question)));
  const seen = question.opened.map(one => one.person);
  const unseen = question.to.filter(name => !seen.includes(name) && !question.answers.some(one => one.person === name));
  return [
    ...drawTheFiles(question, isVote ? number => besideOwn(question, number) : null, false),
    el('p', { class: 'muted', text: [`${question.answers.length} of ${question.to.length} answered`,
      seen.length ? `opened by ${seen.join(', ')}` : null, unseen.length ? `not opened yet by ${unseen.join(', ')}` : null].filter(Boolean).join(' · ') }),
    question.options.length ? el('ul', { class: 'options' }, question.options.map(option => el('li', {
      text: `${option}${option === question.recommend ? ' (the session\'s lean)' : ''}${isVote ? `: ${chose(question, option)}` : ''}` }))) : null,
    question.answers.length
      ? el('ul', { class: 'answers' }, question.answers.map(answer => el('li', {}, [
        el('div', {}, [
          el('p', { class: 'said', text: `${answer.person}: ${answer.votes.length ? `\n${answer.words}` : answer.words}` }),
          answer.passedOnAt ? el('p', { class: 'muted' }, ['Passed on to Claude ', agoNode(answer.passedOnAt)]) : null,
        ]),
        el('div', { class: 'row' }, [
        passOn(`pass/${answer.id}`, answer.passedOnAt ? 'Pass on again' : 'Pass on to Claude', [answer]),
        button(question, `accept/${answer.id}`, { class: 'quiet', text: 'Accept this and close',
          onclick: () => stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/decide`, { answer: answer.id }) }),
        ]),
      ])))
      : el('p', { class: 'muted', text: 'No answers yet.' }),
    ...drawSenders(question),
    drawSentIn(question, tickedOf(question), tick),
    question.answers.length || question.uploads.length ? el('label', { class: 'field' }, ['A note to go with what you pass on (optional)', note]) : null,
    question.answers.length > 1 || question.uploads.length ? el('div', { class: 'row' }, [
      question.answers.length > 1 ? passOn('pass/all', 'Pass all answers on to Claude', question.answers) : null,
      question.uploads.length ? pickFiles : null]) : null,
    el('label', { class: 'field' }, ['Or decide in your own words', own]),
    el('div', { class: 'row' }, [
      isVote && question.answers.length ? button(question, 'tally', { class: 'quiet', text: 'Write down the votes as they stand',
        onclick: () => { own.value = [own.value.trim(), tally(question)].filter(Boolean).join('\n'); write(question, 'own', own.value); own.focus(); } }) : null,
      button(question, 'decide', { text: 'Decide and close',
        onclick: () => own.value.trim()
          && stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/decide`, { text: own.value }) }),
      withdraw,
    ]),
    el('p', { class: 'hint', text: 'Answers come to you only. It stays open, and they can change their answers, until you decide. What you pass on, and your decision, go to every session of this project.' }),
  ];
}

function drawTheirQuestion(question) {
  const mine = question.answers[0];
  if (question.files && voteOf(asItem(question))) return drawTheirVote(question, mine);
  const draft = state.stakeholderDrafts.get(question.id) || {};
  const choice = draft.choice !== undefined ? draft.choice : (mine ? mine.choice : null);
  const words = box(question, 'text', mine ? mine.text : '', 'textarea', 'Your answer, in words');
  const buttons = question.options.map(option => button(question, `option/${option}`, {
    class: 'option', 'aria-pressed': String(option === choice),
    text: option === question.recommend ? `${option} (suggested)` : option,
    onclick: () => { write(question, 'choice', option === choice ? null : option); render(); },
  }));
  return [
    ...drawTheFiles(question, null, true),
    drawOwnFiles(question),
    buttons.length ? el('div', { class: 'row' }, buttons) : null,
    el('label', { class: 'field' }, ['In words (optional with a choice)', words]),
    el('div', { class: 'row' }, [button(question, 'answer', { text: mine ? 'Change my answer' : 'Send my answer',
      onclick: () => stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/answer`, { choice, text: words.value }) })]),
    mine ? el('p', { class: 'note good', text: `Your answer: ${[mine.choice, mine.text].filter(Boolean).join(': ')}` }) : null,
  ];
}

function drawTheirVote(question, mine) {
  const item = asItem(question);
  const said = mine ? el('p', { class: 'note good said', text: `Your answer:\n${mine.words}` }) : null;
  if (hasOwnPage(item) && !isReviewing(`s/${question.id}`)) return [...drawTheFiles(question, null, true), drawOwnFiles(question), said];
  const form = votingForm(HERE, item, asText(question.owner), mine || null);
  form.show(true, state.stakeholderBusy.has(question.id),
    (_, votes) => stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/answer`, votes));
  return [...drawTheFiles(question, form.beside, true), drawOwnFiles(question), form.end, said];
}

function drawDecided(question) {
  const said = question.answers.length && !question.mine ? el('p', { class: 'muted said', text: `Your answer:\n${question.answers[0].words}` }) : null;
  return [...drawTheFiles(question, question.mine && question.files && voteOf(asItem(question)) ? number => besideOwn(question, number) : null, false),
    question.mine ? drawSentIn(question, [], null) : drawOwnFiles(question),
    said, el('p', { class: 'note good said', text: `Decided: ${asText(question.decision)}` })];
}

// The project's Discord channel: told, link only, when a stakeholder question
// goes out. The webhook is set here and never shown back.
export function drawDiscord(box, path, settings, error) {
  const input = el('input', { type: 'url', 'aria-label': 'Discord channel webhook', autocomplete: 'off',
    placeholder: settings.discord ? 'Set: paste a new one to change it' : 'https://discord.com/api/webhooks/...' });
  const save = webhook => call('PUT', path, { discordWebhook: webhook })
    .then(next => drawDiscord(box, path, next, error))
    .catch(failure => { error.textContent = asText(failure.message); });
  fill(box,
    el('p', { class: 'hint', text: settings.discord
      ? 'A Discord channel is told when a stakeholder question goes out: a link only, never the question.'
      : 'Tell a Discord channel when a stakeholder question goes out (a link only, never the question): paste its webhook.' }),
    el('div', { class: 'row' }, [
      input,
      el('button', { type: 'button', text: 'Save', onclick: () => input.value.trim() && save(input.value.trim()) }),
      settings.discord ? el('button', { type: 'button', class: 'quiet', text: 'Stop telling Discord', onclick: () => save('') }) : null,
    ]),
    settings.discord && settings.unmentioned.length
      ? el('p', { class: 'hint', text: `Not mentioned there, having no Discord id here: ${settings.unmentioned.join(', ')}.` })
      : null,
  );
}
