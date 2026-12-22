import { call, connected } from '../shared/api.js';
import { $, ago, asText, el, fill } from '../shared/dom.js';
import { render, state } from './state.js';

export async function loadStakeholder(draw) {
  let questions = [];
  try {
    ({ questions } = await call('GET', '/v1/stakeholder-questions'));
  } catch {
    questions = [];
  }
  if (!connected()) return;  // Signed out while it was on its way.
  state.stakeholder = questions;
  if (draw) render();
}

function stakeholderInView(question) {
  const view = state.view;
  if (!view.project || !question.mine) return true;
  return `${asText(question.machine)}\u0001${asText(question.root)}`.toLowerCase() === view.project.toLowerCase();
}

export function drawStakeholder() {
  const shown = (state.stakeholder || []).filter(one => one.state !== 'withdrawn' && stakeholderInView(one));
  const drawn = JSON.stringify([shown, state.view.project]);
  if (drawn === state.stakeholderDrawn) return;
  state.stakeholderDrawn = drawn;
  const open = shown.filter(one => one.state !== 'decided');
  const decided = shown.filter(one => one.state === 'decided');
  $('stakeholder').hidden = shown.length === 0;
  fill($('stakeholder-list'),
    ...open.map(one => (one.mine ? drawOwnQuestion(one) : drawTheirQuestion(one))),
    decided.length ? el('details', {}, [el('summary', { text: `Decided (${decided.length})` }),
      ...decided.map(drawDecided)]) : null,
  );
}

const sq = question => `s${question.id}`;

function stakeholderHead(question) {
  return [
    el('p', { class: 'title' }, [el('span', { class: 'item-id', text: sq(question) }), asText(question.title)]),
    el('p', { class: 'muted', text: question.mine
      ? [question.project, question.state === 'draft' ? 'draft: not sent' : `for ${question.to.join(', ') || 'no one yet'}`,
        ago(question.sentAt || question.createdAt)].filter(Boolean).join(' · ')
      : `${asText(question.project)}, from ${asText(question.owner)} · ${ago(question.sentAt || question.createdAt)}` }),
    question.context ? el('p', { class: 'text', text: asText(question.context) }) : null,
  ];
}

async function stakeholderCall(path, body, error) {
  try {
    await call('POST', path, body);
    await loadStakeholder(true);
  } catch (failure) {
    error.textContent = asText(failure.message);
  }
}

function drawOwnQuestion(question) {
  const error = el('p', { class: 'note bad', role: 'alert' });
  const path = `/v1/stakeholder-questions/${question.id}`;
  const withdraw = el('button', { type: 'button', class: 'quiet', text: 'Withdraw',
    onclick: () => window.confirm(`Withdraw ${sq(question)}?`) && stakeholderCall(`${path}/withdraw`, undefined, error) });
  if (question.state === 'draft') {
    const title = el('input', { type: 'text', 'aria-label': 'Question', value: question.title });
    const context = el('textarea', { 'aria-label': 'What they need to know' });
    context.value = question.context;
    const options = el('textarea', { 'aria-label': 'Options, one a line' });
    options.value = question.options.join('\n');
    const to = el('input', { type: 'text', 'aria-label': 'For (names, or empty for all)', value: question.to.join(', ') });
    const send = () => stakeholderCall(`${path}/send`, {
      title: title.value.trim(), context: context.value,
      options: options.value.split('\n').map(line => line.trim()).filter(Boolean),
      to: to.value.split(',').map(name => name.trim()).filter(Boolean),
    }, error);
    return el('article', { class: 'held stakeholder-q', id: sq(question) }, [
      ...stakeholderHead(question),
      el('label', { class: 'field' }, ['Question', title]),
      el('label', { class: 'field' }, ['What they need to know', context]),
      el('label', { class: 'field' }, ['Options, one a line', options]),
      el('label', { class: 'field' }, ['For (names; empty for all stakeholders)', to]),
      el('div', { class: 'row' }, [el('button', { type: 'button', text: 'Send to stakeholders', onclick: send }), withdraw]),
      error,
    ]);
  }
  const own = el('textarea', { 'aria-label': 'Your decision, in your own words' });
  return el('article', { class: 'held stakeholder-q', id: sq(question) }, [
    ...stakeholderHead(question),
    question.options.length ? el('ul', { class: 'options' }, question.options.map(option => el('li', {
      text: option === question.recommend ? `${option} (the session's lean)` : option }))) : null,
    question.answers.length
      ? el('ul', { class: 'answers' }, question.answers.map(answer => el('li', {}, [
        el('span', { text: `${answer.person}: ${[answer.choice, answer.text].filter(Boolean).join(': ')}` }),
        el('button', { type: 'button', class: 'quiet', text: 'Accept this',
          onclick: () => stakeholderCall(`${path}/decide`, { answer: answer.id }, error) }),
      ])))
      : el('p', { class: 'muted', text: 'No answers yet.' }),
    el('label', { class: 'field' }, ['Or decide in your own words', own]),
    el('div', { class: 'row' }, [
      el('button', { type: 'button', text: 'Decide', onclick: () => own.value.trim() && stakeholderCall(`${path}/decide`, { text: own.value }, error) }),
      withdraw,
    ]),
    el('p', { class: 'hint', text: 'Answers come to you only. The decision you make goes to every session of this project.' }),
    error,
  ]);
}

function drawTheirQuestion(question) {
  const error = el('p', { class: 'note bad', role: 'alert' });
  const mine = question.answers[0];
  let choice = mine ? mine.choice : null;
  const words = el('textarea', { 'aria-label': 'Your answer, in words' });
  words.value = mine ? mine.text : '';
  const buttons = question.options.map(option => el('button', {
    type: 'button', class: 'option', 'aria-pressed': String(option === choice),
    text: option === question.recommend ? `${option} (suggested)` : option,
    onclick: event => {
      choice = option === choice ? null : option;
      for (const one of buttons) one.setAttribute('aria-pressed', String(one === event.currentTarget && choice !== null));
    },
  }));
  if (question.state === 'decided') return drawDecided(question);
  return el('article', { class: 'held stakeholder-q', id: sq(question) }, [
    ...stakeholderHead(question),
    buttons.length ? el('div', { class: 'row' }, buttons) : null,
    el('label', { class: 'field' }, ['In words (optional with a choice)', words]),
    el('div', { class: 'row' }, [el('button', { type: 'button', text: mine ? 'Change my answer' : 'Send my answer',
      onclick: () => stakeholderCall(`/v1/stakeholder-questions/${question.id}/answer`,
        { choice, text: words.value }, error) })]),
    mine ? el('p', { class: 'note good', text: `Your answer: ${[mine.choice, mine.text].filter(Boolean).join(': ')}` }) : null,
    error,
  ]);
}

function drawDecided(question) {
  return el('article', { class: 'held stakeholder-q', id: sq(question) }, [
    ...stakeholderHead(question),
    el('p', { class: 'note good', text: `Decided: ${asText(question.decision)}` }),
  ]);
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
