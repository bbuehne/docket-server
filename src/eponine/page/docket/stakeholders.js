import { call, connected } from '../shared/api.js';
import { $, agoNode, asText, el, fill } from '../shared/dom.js';
import { render, state } from './state.js';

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
  fill($('stakeholder-list'),
    ...open.map(card),
    decided.length ? el('details', { open: state.decidedOpen, ontoggle: event => { state.decidedOpen = event.target.open; } }, [
      el('summary', { text: `Decided (${decided.length})`, 'data-focus': 'decided' }), ...decided.map(card)]) : null,
  );
}

// A question is drawn again only when it changed, so what is being written
// under one stays as it is while others come and go.
function card(question) {
  const { id } = question;
  const draft = state.stakeholderDrafts.get(id);
  const signature = JSON.stringify([question, state.stakeholderBusy.has(id), state.stakeholderErrors.get(id) || null,
    draft && draft.choice !== undefined ? [draft.choice] : null]);
  const kept = state.stakeholderCards.get(id);
  if (kept && kept.signature === signature) return kept.node;
  const inside = question.state === 'decided' ? drawDecided(question)
    : question.mine ? drawOwnQuestion(question) : drawTheirQuestion(question);
  const error = state.stakeholderErrors.get(id);
  const node = el('article', { class: 'held stakeholder-q', id: sq(question), 'data-key': sq(question), tabindex: '-1' }, [
    ...stakeholderHead(question),
    ...inside,
    error ? el('p', { class: 'note bad', role: 'alert', text: error }) : null,
  ]);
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
  try {
    await call('POST', path, body);
    // What was written while it was on its way was not sent: it stays.
    if (JSON.stringify(state.stakeholderDrafts.get(id)) === sent) state.stakeholderDrafts.delete(id);
  } catch (failure) {
    if (connected()) state.stakeholderErrors.set(id, asText(failure.message));
  }
  // Refused or not, it may have changed.
  await loadStakeholder(false);
  state.stakeholderBusy.delete(id);
  render();
}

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
      to: to.value.split(',').map(name => name.trim()).filter(Boolean),
    });
    return [
      el('label', { class: 'field' }, ['Question', title]),
      el('label', { class: 'field' }, ['What they need to know', context]),
      el('label', { class: 'field' }, ['Options, one a line', options]),
      el('label', { class: 'field' }, ['For (names; empty for all stakeholders)', to]),
      el('div', { class: 'row' }, [button(question, 'send', { text: 'Send to stakeholders', onclick: send }), withdraw]),
    ];
  }
  const own = box(question, 'own', '', 'textarea', 'Your decision, in your own words');
  return [
    question.options.length ? el('ul', { class: 'options' }, question.options.map(option => el('li', {
      text: option === question.recommend ? `${option} (the session's lean)` : option }))) : null,
    question.answers.length
      ? el('ul', { class: 'answers' }, question.answers.map(answer => el('li', {}, [
        el('span', { text: `${answer.person}: ${[answer.choice, answer.text].filter(Boolean).join(': ')}` }),
        button(question, `accept/${answer.id}`, { class: 'quiet', text: 'Accept this',
          onclick: () => stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/decide`, { answer: answer.id }) }),
      ])))
      : el('p', { class: 'muted', text: 'No answers yet.' }),
    el('label', { class: 'field' }, ['Or decide in your own words', own]),
    el('div', { class: 'row' }, [
      button(question, 'decide', { text: 'Decide',
        onclick: () => own.value.trim()
          && stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/decide`, { text: own.value }) }),
      withdraw,
    ]),
    el('p', { class: 'hint', text: 'Answers come to you only. The decision you make goes to every session of this project.' }),
  ];
}

function drawTheirQuestion(question) {
  const mine = question.answers[0];
  const draft = state.stakeholderDrafts.get(question.id) || {};
  const choice = draft.choice !== undefined ? draft.choice : (mine ? mine.choice : null);
  const words = box(question, 'text', mine ? mine.text : '', 'textarea', 'Your answer, in words');
  const buttons = question.options.map(option => button(question, `option/${option}`, {
    class: 'option', 'aria-pressed': String(option === choice),
    text: option === question.recommend ? `${option} (suggested)` : option,
    onclick: () => { write(question, 'choice', option === choice ? null : option); render(); },
  }));
  return [
    buttons.length ? el('div', { class: 'row' }, buttons) : null,
    el('label', { class: 'field' }, ['In words (optional with a choice)', words]),
    el('div', { class: 'row' }, [button(question, 'answer', { text: mine ? 'Change my answer' : 'Send my answer',
      onclick: () => stakeholderCall(question, `/v1/stakeholder-questions/${question.id}/answer`, { choice, text: words.value }) })]),
    mine ? el('p', { class: 'note good', text: `Your answer: ${[mine.choice, mine.text].filter(Boolean).join(': ')}` }) : null,
  ];
}

function drawDecided(question) {
  return [el('p', { class: 'note good', text: `Decided: ${asText(question.decision)}` })];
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
