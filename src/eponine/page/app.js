// The docket page: a person's queue from every session, on a phone or any
// browser, with the same controls as CC-Docket's pane.
//
// Everything an item says was written by a model, and is shown as text only:
// this file never builds HTML from strings, never follows a link from an item,
// and never runs anything it is sent. (tests/test_page.py refuses every way
// of writing markup into the page.)

'use strict';

const CLIENT = 'docket page';
const KEY_STORE = 'docket.key';

const state = {
  key: null,            // a pasted key, sent in a header; null when signed in by password
  signedIn: false,      // signed in by password: the key is in a cookie this script never sees
  targets: new Map(),   // target id -> target, with its items
  review: [],           // responses held for the person's review
  stakeholder: [],      // stakeholder questions: the person's own projects', and those sent to them
  stakeholderDrawn: null, // what the stakeholder section was last drawn from
  latest: new Map(),    // "target/item" -> the newest response to it
  drafts: new Map(),    // "target/item" -> { text, picks } the person is composing
  busy: new Set(),      // "target/item" with a request on its way
  errors: new Map(),    // "target/item" -> a refusal to show under the item
  cards: new Map(),     // "target/item" -> { signature, node }: cards kept across renders
  stream: null,         // the AbortController of the open event stream
  live: false,          // whether the stream is connected now
  signing: null,        // { pair, fingerprint } once this device's signing key is registered
  signingReady: null,   // the registration under way, for what must wait for it
  me: null,             // the signed-in person's name, to tell their answers from others'
  headFor: null,        // which project's banner is drawn, so a share being typed survives renders
  view: {               // what the person chose to see; project comes from the address
    project: null, kind: 'all', search: '', hideMoved: true, hideDeferred: false, openAll: false,
  },
  opened: new Set(),    // "target/item" opened from its compact row
  linked: null,         // what a notification or link asked to see, until it is shown
};

// -- small helpers ---------------------------------------------------------

function el(tag, props, children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name === 'class') node.className = value;
    else if (name === 'text') node.textContent = String(value);
    else if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? '' : String(value));
  }
  for (const child of [].concat(children || [])) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

// Replaces what a node holds, leaving out what isn't there: the browser's own
// replaceChildren would write a missing one as the word "null".
function fill(node, ...children) {
  node.replaceChildren(...children.filter(child => child !== null && child !== undefined && child !== false));
}

const $ = id => document.getElementById(id);
const keyOf = (target, item) => `${target}/${item}`;
const asText = value => (value === undefined || value === null ? '' : String(value));
const optionLabel = option => asText(option && typeof option === 'object' ? (option.label ?? option.text ?? '') : option);

function toMillis(when) {
  if (typeof when === 'number') return when > 1e12 ? when : when * 1000;
  if (typeof when === 'string') {
    const parsed = Date.parse(when);
    return Number.isNaN(parsed) ? null : parsed;
  }
  return null;
}

function ago(when) {
  const at = toMillis(when);
  if (at === null) return '';
  const seconds = Math.max(0, Math.round((Date.now() - at) / 1000));
  if (seconds < 60) return 'just now';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.round(hours / 24)} days ago`;
}

function said(response) {
  const body = response.body || {};
  const words = asText(body.text).trim();
  // A follow-up keeps what the first response carried: say it the same way.
  let action = response.action;
  if (action === 'followup') {
    action = typeof body.isDone === 'boolean' ? 'finish' : typeof body.isDeferred === 'boolean' ? 'defer'
      : body.group ? 'send' : 'answer';
  }
  switch (action) {
    case 'finish':
      return (body.isDone ? 'Done' : "Can't do it") + (words ? `: ${words}` : '');
    case 'defer':
      return body.isDeferred ? 'Set aside' : 'Brought back';
    case 'discuss':
      return "Let's discuss";
    case 'send':
      return 'Send what I have';
    case 'keep':
      return 'Cleared: keep what Claude went with';
    default: {
      const picked = (body.choices || []).map(asText).join(', ');
      return [picked, words].filter(Boolean).join(' — ');
    }
  }
}

// -- talking to the server ---------------------------------------------------

class Refused extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
  }
}

const connected = () => state.key !== null || state.signedIn;

// A pasted key goes in a header and the cookie stays out; signed in by
// password, the browser sends its cookie, to this server only.
function credentialsOf() {
  return state.key
    ? { headers: { Authorization: `Bearer ${state.key}` }, credentials: 'omit' }
    : { headers: {}, credentials: 'same-origin' };
}

async function call(method, path, body, quiet) {
  const how = credentialsOf();
  const answer = await fetch(path, {
    method,
    headers: {
      ...how.headers,
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
    credentials: how.credentials,
    referrerPolicy: 'no-referrer',
  });
  if (answer.status === 401 && !quiet) {
    signOut(state.key ? 'The server no longer accepts this key. Paste another.' : 'Signed out. Sign in again.');
    throw new Refused(401, 'unknown, revoked or expired key');
  }
  let data = null;
  try {
    data = await answer.json();
  } catch {
    data = null;
  }
  if (!answer.ok) {
    const detail = data && data.detail;
    throw new Refused(answer.status, typeof detail === 'string' ? detail : `The server answered ${answer.status}.`);
  }
  return data;
}

async function loadAll() {
  const [listed, held] = await Promise.all([call('GET', '/v1/targets'), call('GET', '/v1/review')]);
  await loadStakeholder(false);
  if (!connected()) return;  // Signed out while it was on its way.
  state.targets = new Map(listed.targets.map(target => [target.id, target]));
  state.review = held.responses;
  for (const response of held.responses) note(response);
  for (const target of listed.targets) noteAnswersIn(target.items);
  render();
}

// What became of each item's newest response. The stream tells of every
// change in order, so while it is live it alone moves this on: the reply to a
// POST can arrive after the stream has told of later states, and would undo
// them. A reply counts only while the stream is down, until it reconnects and
// everything is read again.
function note(response) {
  const key = keyOf(response.target, response.item);
  const known = state.latest.get(key);
  if (!known || known.id === response.id || (response.receivedAt ?? 0) >= (known.receivedAt ?? 0)) {
    state.latest.set(key, response);
  }
}

// The server lists, with each item, its newest answer not yet settled: so
// after a reload the page still knows an answer is on its way, and offers no
// second one.
function noteAnswersIn(items) {
  for (const item of Array.isArray(items) ? items : []) {
    if (item.response) note(item.response);
  }
}

const UNSETTLED = new Set(['pending', 'delivered', 'review']);
const unsettled = response => Boolean(response && UNSETTLED.has(response.state));

function heldAgain(response) {
  state.review = state.review.filter(one => one.id !== response.id);
  if (response.state === 'review') state.review.push(response);
}

function fromReply(response) {
  if (state.live) return;
  note(response);
  heldAgain(response);
}

// The live connection. EventSource can't send a key in a header, so the stream
// is read with fetch. After any gap, everything is read again: events missed
// while away are not replayed.
async function listen() {
  if (state.stream) state.stream.abort();
  const stop = new AbortController();
  state.stream = stop;
  let wait = 1000;
  while (!stop.signal.aborted && connected()) {
    try {
      const how = credentialsOf();
      const answer = await fetch('/v1/events', {
        headers: how.headers,
        cache: 'no-store',
        credentials: how.credentials,
        signal: stop.signal,
      });
      if (answer.status === 401) {
        signOut(state.key ? 'The server no longer accepts this key. Paste another.' : 'Signed out. Sign in again.');
        return;
      }
      if (!answer.ok || !answer.body) throw new Error(`events: ${answer.status}`);
      const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value.replace(/\r\n?/g, '\n');
        let cut;
        while ((cut = buffer.indexOf('\n\n')) >= 0) {
          const block = buffer.slice(0, cut);
          buffer = buffer.slice(cut + 2);
          const event = parseEvent(block);
          if (event.name === 'hello') {
            wait = 1000;
            await loadAll();
            state.live = true;
            showLink('live', 'Live');
          } else if (event.name) {
            handle(event.name, event.data);
          }
        }
      }
      throw new Error('events: the stream ended');
    } catch (error) {
      state.live = false;
      if (stop.signal.aborted) return;
      showLink('down', `Reconnecting in ${Math.round(wait / 1000)} s`);
      await new Promise(resolve => setTimeout(resolve, wait));
      wait = Math.min(wait * 2, 30000);
    }
  }
}

function parseEvent(block) {
  let name = '';
  const data = [];
  for (const line of block.split('\n')) {
    if (line.startsWith(':')) continue;
    const colon = line.indexOf(':');
    const field = colon < 0 ? line : line.slice(0, colon);
    const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '');
    if (field === 'event') name = value;
    else if (field === 'data') data.push(value);
  }
  let parsed = null;
  try {
    parsed = data.length ? JSON.parse(data.join('\n')) : null;
  } catch {
    parsed = null;
  }
  return { name, data: parsed };
}

function handle(name, data) {
  if (!data) return;
  if (name === 'target') {
    const known = state.targets.get(data.id);
    state.targets.set(data.id, { ...(known || { items: [] }), ...data });
  } else if (name === 'queue') {
    const known = state.targets.get(data.target);
    if (!known) {
      loadAll().catch(() => {});
      return;
    }
    known.items = data.items;
    noteAnswersIn(data.items);
  } else if (name === 'response') {
    note(data);
    heldAgain(data);
  } else if (name === 'stakeholder') {
    loadStakeholder(true).catch(() => {});
    return;
  }
  render();
}

// -- stakeholder questions ----------------------------------------------------------
//
// Questions about what to build, for the people who decide it. The owner sends a
// session's draft, sees every answer, and decides; a stakeholder answers. The
// section is drawn again only when its questions change, so typing survives the
// page's other live updates.

async function loadStakeholder(draw) {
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

function drawStakeholder() {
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

// A notification or a notice names what it is about in the address: #s12 for a
// stakeholder question, #i/<session>/<item> for an item. That opens it, once it
// has been read from the server, and past any filter that would hide it.
function openLinked(hash) {
  state.linked = /^#(s\d+|i\/[\w-]+\/[\w:.-]+)$/.test(hash) ? hash.slice(1) : null;
}

function showLinked() {
  if (!state.linked) return;
  const [kind, session, id] = state.linked.split('/');
  if (kind !== 'i') {
    const question = document.getElementById(kind);
    if (!question) return;
    state.linked = null;
    question.scrollIntoView({ block: 'start' });
    return;
  }
  const target = state.targets.get(session);
  const item = target && (target.items || []).find(one => one.id === id);
  if (!item) return;
  state.linked = null;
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
function drawDiscord(box, path, settings, error) {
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

// -- what the person does -------------------------------------------------------

async function respond(target, item, action, extra) {
  const key = keyOf(target.id, item.id);
  if (state.busy.has(key)) return;
  state.busy.add(key);
  state.errors.delete(key);
  render();
  try {
    const body = await signed(target.id, item.id, {
      action,
      itemRevision: item.revision,
      client: CLIENT,
      sentAt: Date.now() / 1000,
      ...extra,
    });
    const response = await call('POST', `/v1/targets/${encodeURIComponent(target.id)}/items/${encodeURIComponent(item.id)}/responses`, body);
    fromReply(response);
    if (action === 'answer' || action === 'finish') state.drafts.delete(key);
  } catch (error) {
    state.errors.set(key, error.message);
  } finally {
    state.busy.delete(key);
    render();
  }
}

// An item Claude moved on from: say what it went with, and send the person's
// answer as a correction only once they confirm, as the pane does.
function confirmCorrection(item) {
  if (item.status !== 'assumed') return { ok: true, extra: {} };
  const went = asText((item.meta || {}).assumption);
  const ok = window.confirm(
    `Claude already moved on from this${went ? `, going with: ${went}` : ''}. ` +
    'It may have built on that. Send yours as a correction?');
  return { ok, extra: { asCorrection: true } };
}

function answer(target, item, choices, text) {
  const { ok, extra } = confirmCorrection(item);
  if (!ok) return;
  respond(target, item, 'answer', { choices, text, ...extra });
}

async function resolve(response, decision) {
  const key = `review/${response.id}`;
  if (state.busy.has(key)) return;
  state.busy.add(key);
  state.errors.delete(key);
  render();
  try {
    const settled = await call('POST', `/v1/responses/${encodeURIComponent(response.id)}/resolve`,
      decision === 'send' ? await signedResend(response) : { decision });
    fromReply(settled);
  } catch (error) {
    state.errors.set(key, error.message);
  } finally {
    state.busy.delete(key);
    render();
  }
}

// -- drawing ------------------------------------------------------------------

function showLink(kind, words) {
  const link = $('link');
  link.className = `link ${kind}`;
  link.textContent = words;
}

const STATE_WORDS = {
  pending: ['Sent. Waiting for the session to take it.', ''],
  delivered: ['With the session.', ''],
  accepted: ['Applied.', 'good'],
  review: ['Held for your review.', 'warn'],
};

function responseNote(response) {
  if (!response) return null;
  const words = response.waiting === 'trust'
    ? [`Waiting for you to trust this device in Claude Code${response.signature
      ? ` (fingerprint ${asText(response.signature.key)})` : ''}.`, 'warn']
    : STATE_WORDS[response.state];
  if (!words) return null;
  const from = !response.person || response.person === state.me
    ? (response.client === CLIENT ? 'You' : asText(response.client))
    : `${asText(response.person)} (${asText(response.client)})`;
  const reason = response.state === 'review' && response.reason ? ` ${asText(response.reason)}` : '';
  return el('p', { class: `note ${words[1]}` }, `${from}: ${said(response)}. ${words[0]}${reason}`);
}

function drawItem(target, item) {
  const key = keyOf(target.id, item.id);
  const content = item.content || {};
  const meta = item.meta || {};
  const busy = state.busy.has(key);
  const draft = state.drafts.get(key) || { text: '', picks: [] };
  state.drafts.set(key, draft);
  const assumed = item.status === 'assumed';
  const deferred = meta.isDeferred === true;

  const chips = [];
  if (meta.priority) chips.push(el('span', { class: `chip ${asText(meta.priority)}`, text: asText(meta.priority) }));
  if (meta.ifUnanswered === 'blocked') chips.push(el('span', { class: 'chip blocked', text: meta.blocks ? `blocks ${asText(meta.blocks)}` : 'blocked' }));
  else if (meta.ifUnanswered === 'wait') chips.push(el('span', { class: 'chip wait', text: meta.blocks ? `waits: ${asText(meta.blocks)}` : 'waits' }));
  if (item.kind === 'task') chips.push(el('span', { class: 'chip', text: 'for you to do' }));
  if (deferred) chips.push(el('span', { class: 'chip', text: 'set aside' }));
  if (meta.askedBy) chips.push(el('span', { class: 'chip', text: `asked by ${asText(meta.askedBy)}` }));
  if (meta.askedAt) chips.push(el('span', { class: 'chip', text: ago(meta.askedAt) }));

  const parts = [
    // Folds the card back to its one-line row. Only the view changes: it
    // sends nothing and the item stays exactly as it is.
    state.view.openAll ? null : el('button', {
      type: 'button', class: 'quiet collapse-item', 'aria-expanded': 'true',
      'aria-label': 'Collapse to one line (nothing is sent)', title: 'Show as one line again. Nothing is sent.',
      text: '▴ Collapse',
      onclick: () => { state.opened.delete(key); render(); },
    }),
    el('p', { class: 'title' }, [el('span', { class: 'item-id', text: asText(item.id) }), asText(item.title)]),
    chips.length ? el('div', { class: 'chips' }, chips) : null,
  ];
  if (content.context) parts.push(el('p', { class: 'text', text: content.context }));
  if (assumed) {
    parts.push(el('p', { class: 'note warn', text: `Claude moved on${meta.assumption ? `, going with: ${asText(meta.assumption)}` : '.'}` }));
  }
  if (meta.recommend) {
    parts.push(el('p', { class: 'muted', text: `Claude would pick: ${asText(meta.recommend)}${meta.because ? ` — ${asText(meta.because)}` : ''}` }));
  }
  if (meta.heldAnswer) {
    parts.push(el('p', { class: 'note', text: `Held in its group: ${asText(meta.heldAnswer)}` }));
  }

  if (item.kind === 'task') {
    const steps = Array.isArray(content.steps) ? content.steps : [];
    if (steps.length) parts.push(el('ol', { class: 'steps' }, steps.map(step => el('li', { text: asText(step) }))));
    if (content.check) parts.push(el('p', { class: 'muted', text: `Claude will check: ${asText(content.check)}` }));
  }

  // While an answer to this item is on its way, or held for review, the page
  // offers no second one: it would only be held behind the first.
  const waiting = state.latest.get(key);
  if (unsettled(waiting)) {
    const after = responseNote(waiting);
    if (after) parts.push(after);
    if (waiting.state === 'review') {
      parts.push(el('p', { class: 'muted', text: 'Send it or dismiss it under "Needs your review" before answering again.' }));
    }
    if (waiting.waiting === 'trust') {
      // The session has it and holds it: trusting the device there applies
      // it, or it can be taken back here.
      const busy = state.busy.has(`review/${waiting.id}`);
      parts.push(el('div', { class: 'row' }, [
        el('button', { type: 'button', class: 'quiet', disabled: busy, text: 'Withdraw this answer',
          onclick: () => resolve(waiting, 'dismiss') }),
      ]));
      const error = state.errors.get(`review/${waiting.id}`);
      if (error) parts.push(el('p', { class: 'note bad', role: 'alert', text: error }));
    }
    return el('article', { class: `item${assumed ? ' assumed' : ''}${deferred ? ' deferred' : ''}`, 'data-key': key }, parts);
  }
  if (target.access === 'see') {
    parts.push(el('p', { class: 'muted', text: `Shared with you by ${asText(target.owner)} to see, not to answer.` }));
    return el('article', { class: `item${assumed ? ' assumed' : ''}${deferred ? ' deferred' : ''}`, 'data-key': key }, parts);
  }
  if (target.endedAt) {
    parts.push(el('p', { class: 'muted', text: 'This session has ended. An answer waits for it until it resumes.' }));
  }

  // The controls.
  const text = el('textarea', {
    placeholder: item.kind === 'task' ? 'A note, if you cannot do it (optional)' : 'Or write an answer',
    'aria-label': item.kind === 'task' ? 'Note' : 'Your answer',
    oninput: event => { draft.text = event.target.value; },
  });
  text.value = draft.text;
  text.dataset.focus = `${key}/text`;

  if (item.kind === 'question') {
    const options = (Array.isArray(content.options) ? content.options : []).map(optionLabel).filter(Boolean);
    const isMulti = content.isMulti === true;
    const recommended = asText(meta.recommend);
    if (options.length) {
      parts.push(el('div', { class: 'options' }, options.map(label => {
        const picked = draft.picks.includes(label);
        return el('button', {
          type: 'button',
          class: `option${picked ? ' picked' : ''}${label === recommended ? ' recommended' : ''}`,
          'aria-pressed': isMulti ? String(picked) : undefined,
          disabled: busy,
          text: label,
          onclick: () => {
            if (!isMulti) {
              answer(target, item, [label], draft.text.trim());
              return;
            }
            draft.picks = picked ? draft.picks.filter(one => one !== label) : draft.picks.concat([label]);
            render();
          },
        });
      })));
    }
    parts.push(text);
    parts.push(el('div', { class: 'row' }, [
      el('button', {
        type: 'button',
        disabled: busy,
        text: isMulti && options.length ? 'Send' : 'Send answer',
        onclick: () => {
          const words = draft.text.trim();
          const picks = isMulti ? draft.picks.slice() : [];
          if (!picks.length && !words) {
            state.errors.set(key, isMulti ? 'Pick at least one option, or write an answer.' : 'Write an answer, or press an option.');
            render();
            return;
          }
          answer(target, item, picks, words);
        },
      }),
    ]));
  } else if (item.kind === 'task') {
    parts.push(text);
    parts.push(el('div', { class: 'row' }, [
      el('button', { type: 'button', disabled: busy, text: 'Done', onclick: () => respond(target, item, 'finish', { isDone: true, text: draft.text.trim() }) }),
      el('button', { type: 'button', class: 'quiet', disabled: busy, text: "Can't do it", onclick: () => respond(target, item, 'finish', { isDone: false, text: draft.text.trim() }) }),
    ]));
  } else {
    parts.push(el('p', { class: 'muted', text: `This page doesn't know "${asText(item.kind)}" items. Its content:` }));
    parts.push(el('pre', { class: 'text', text: JSON.stringify(content, null, 2) }));
  }

  const secondary = [
    assumed ? el('button', {
      type: 'button',
      disabled: busy,
      text: 'Clear: keep what Claude went with',
      onclick: () => respond(target, item, 'keep', {}),
    }) : null,
    el('button', {
      type: 'button',
      class: 'quiet',
      disabled: busy,
      text: "Let's discuss",
      onclick: () => respond(target, item, 'discuss', assumed ? { asCorrection: true } : {}),
    }),
  ];
  if (!assumed && (item.kind === 'question' || item.kind === 'task')) {
    secondary.push(el('button', {
      type: 'button',
      class: 'quiet',
      disabled: busy,
      text: deferred ? 'Bring back' : 'Defer',
      onclick: () => respond(target, item, 'defer', { isDeferred: !deferred }),
    }));
  }
  parts.push(el('div', { class: 'row' }, secondary));

  const after = responseNote(state.latest.get(key));
  if (after) parts.push(after);
  if (busy) parts.push(el('p', { class: 'muted', text: 'Sending…' }));
  const refusal = state.errors.get(key);
  if (refusal) parts.push(el('p', { class: 'note bad', role: 'alert', text: refusal }));

  return el('article', { class: `item${assumed ? ' assumed' : ''}${deferred ? ' deferred' : ''}`, 'data-key': key }, parts);
}

// A card is rebuilt only when what it shows changed, so a box being typed in
// keeps its focus while other items come and go.
// An item shows as one compact row (its title and what marks it) until it is
// opened: a long queue then fits on a screen. An item being answered, or with
// something to say, stays open.
function isOpen(key) {
  return state.view.openAll || state.opened.has(key) || state.busy.has(key) || state.errors.has(key);
}

function compactRow(target, item) {
  const key = keyOf(target.id, item.id);
  const meta = item.meta || {};
  const marks = [];
  marks.push(el('span', { class: 'chip', text: item.kind === 'task' ? 'task' : 'question' }));
  if (meta.priority) marks.push(el('span', { class: `chip ${asText(meta.priority)}`, text: asText(meta.priority) }));
  if (meta.ifUnanswered === 'blocked') marks.push(el('span', { class: 'chip blocked', text: 'blocked' }));
  if (isMovedOn(item)) marks.push(el('span', { class: 'chip', text: 'moved on' }));
  if (isDeferred(item)) marks.push(el('span', { class: 'chip', text: 'set aside' }));
  const waiting = state.latest.get(key);
  if (unsettled(waiting)) marks.push(el('span', { class: 'chip', text: waiting.state === 'review' ? 'held for review' : 'answered' }));
  return el('button', {
    type: 'button',
    class: 'item-row',
    'aria-expanded': 'false',
    title: 'Open to answer',
    onclick: () => { state.opened.add(key); render(); },
  }, [
    el('span', { class: 'row-title' }, [el('span', { class: 'item-id', text: asText(item.id) }), asText(item.title)]),
    el('span', { class: 'row-marks' }, [...marks, el('span', { class: 'row-open', 'aria-hidden': 'true', text: '▾' })]),
  ]);
}

function card(target, item) {
  const key = keyOf(target.id, item.id);
  if (!isOpen(key)) return compactRow(target, item);
  const draft = state.drafts.get(key);
  const signature = JSON.stringify([
    item, target.endedAt || null, state.view.project, state.view.openAll, colorOf(projectOf(target).key), state.latest.get(key) || null, state.busy.has(key), state.errors.get(key) || null,
    draft ? draft.picks : [], Math.floor(Date.now() / 60000),
  ]);
  const kept = state.cards.get(key);
  if (kept && kept.signature === signature) return kept.node;
  const node = drawItem(target, item);
  state.cards.set(key, { signature, node });
  return node;
}

function drawGroup(target, name, items) {
  const open = items.find(item => item.status === 'open' && !unsettled(state.latest.get(keyOf(target.id, item.id))));
  const head = el('div', { class: 'group-head' }, [
    el('span', { text: `Group: ${name}` }),
    el('button', {
      type: 'button',
      class: 'quiet',
      disabled: !open,
      text: 'Send what I have',
      onclick: () => respond(target, open, 'send', { group: name }),
    }),
  ]);
  return el('div', { class: 'group' }, [head, ...items.map(item => card(target, item))]);
}

// -- projects, and what the person chose to see ----------------------------------
//
// A project is what sessions report as `project` (the main repository, also
// for a linked worktree), else their repository, else their folder: on its
// machine, since the same path on two computers is not the same project.

function projectOf(target) {
  const root = asText(target.project || target.repoRoot || target.root);
  const name = root.split(/[\\/]+/).filter(Boolean).pop() || asText(target.name) || 'Unnamed';
  const owner = target.owner ? asText(target.owner) : null;
  return { key: `${asText(target.machine)}\u0001${root}`, root, name, machine: asText(target.machine), owner,
    access: asText(target.access || 'owner'), muted: target.muted === true };
}

function groupByProject(targets) {
  const byKey = new Map();
  for (const target of targets) {
    const project = projectOf(target);
    if (!byKey.has(project.key)) byKey.set(project.key, { ...project, sessions: [], lastSeen: 0 });
    const entry = byKey.get(project.key);
    entry.sessions.push(target);
    entry.lastSeen = Math.max(entry.lastSeen, target.lastSeen ?? 0);
  }
  const projects = [...byKey.values()];
  // Two projects of the same name on different machines say which is which.
  const names = new Map();
  for (const project of projects) names.set(project.name, (names.get(project.name) || 0) + 1);
  for (const project of projects) {
    project.label = project.owner ? `${project.name} (${project.owner})`
      : names.get(project.name) > 1 && project.machine ? `${project.name} (${project.machine})` : project.name;
    project.sessions.sort((a, b) => (a.endedAt ? 1 : 0) - (b.endedAt ? 1 : 0) || (b.lastSeen ?? 0) - (a.lastSeen ?? 0));
  }
  return projects.sort((a, b) => a.label.localeCompare(b.label));
}

// Each project keeps a colour of its own: chosen from its name, and moved on
// to the next free one when two projects would share it.
const COLORS = 12;
const colorByKey = new Map();
function hashOf(text) {
  let hash = 5381;
  for (const char of text) hash = ((hash * 33) ^ char.codePointAt(0)) >>> 0;
  return hash;
}
function assignColors(projects) {
  colorByKey.clear();
  const taken = new Set();
  for (const project of [...projects].sort((a, b) => a.key.localeCompare(b.key))) {
    let color = hashOf(project.name) % COLORS;
    for (let tries = 0; taken.has(color) && tries < COLORS; tries += 1) color = (color + 1) % COLORS;
    taken.add(color);
    colorByKey.set(project.key, color);
  }
}
const colorOf = key => colorByKey.get(key) ?? hashOf(key) % COLORS;

function projectPill(project) {
  return el('span', { class: `project-pill pc-${colorOf(project.key)}`, title: project.root, text: project.label || project.name });
}

const isMovedOn = item => item.status === 'assumed';
const isDeferred = item => (item.meta || {}).isDeferred === true;

function searchable(target, item) {
  const content = item.content || {};
  const meta = item.meta || {};
  const options = (Array.isArray(content.options) ? content.options : []).map(optionLabel);
  const steps = (Array.isArray(content.steps) ? content.steps : []).map(asText);
  return [item.id, item.title, content.context, content.check, meta.recommend, meta.assumption, meta.blocks, meta.group,
    target.name, projectOf(target).name, ...options, ...steps].map(asText).join('\n').toLowerCase();
}

function passes(target, item) {
  const view = state.view;
  if (view.kind !== 'all' && item.kind !== view.kind) return false;
  if (view.hideMoved && isMovedOn(item)) return false;
  if (view.hideDeferred && isDeferred(item)) return false;
  const words = view.search.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length) {
    const text = searchable(target, item);
    if (!words.every(word => text.includes(word))) return false;
  }
  return true;
}

// The bar of filters: each project as a chip with how many of its items pass
// the other filters; the counts beside the switches say what they hide.
// Clears every item Claude moved on from that is in view and has nothing on
// its way: each is its own response, signed like any other.
async function clearMovedOn() {
  const view = state.view;
  const targets = [...state.targets.values()].filter(target => !view.project || projectOf(target).key === view.project);
  const due = targets.flatMap(target => (target.items || [])
    .filter(item => isMovedOn(item) && !unsettled(state.latest.get(keyOf(target.id, item.id))))
    .map(item => [target, item]));
  if (!due.length) return;
  const where = view.project ? ` in ${projectOf(targets[0]).label}` : '';
  if (!window.confirm(`Clear ${due.length} item${due.length === 1 ? '' : 's'} Claude moved on from${where}? Each session keeps what it went with.`)) return;
  for (const [target, item] of due) await respond(target, item, 'keep', {});
}

function drawFilters(projects) {
  const view = state.view;
  const all = projects.flatMap(project => project.sessions.flatMap(target => target.items.map(item => [target, item])));
  const counted = (target, item) => {
    if (view.kind !== 'all' && item.kind !== view.kind) return false;
    return passes(target, item);
  };
  const countFor = project => project.sessions.reduce((sum, target) => sum + target.items.filter(item => counted(target, item)).length, 0);
  const movedOn = all.filter(([target, item]) => isMovedOn(item) && !unsettled(state.latest.get(keyOf(target.id, item.id)))
    && (!view.project || projectOf(target).key === view.project)).length;
  $('moved-count').textContent = `(${all.filter(([, item]) => isMovedOn(item)).length})`;
  $('clear-moved').hidden = movedOn === 0;
  $('clear-moved').textContent = `Clear all moved-on (${movedOn})`;
  $('deferred-count').textContent = `(${all.filter(([, item]) => isDeferred(item)).length})`;
  for (const button of document.querySelectorAll('.segmented button')) {
    button.setAttribute('aria-pressed', String(button.dataset.kind === view.kind));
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

// Mutes a project shared with you: its items still show here, but notify none
// of your devices. The server applies it to every session of the project.
async function toggleMute(project) {
  const session = project.sessions && project.sessions[0];
  if (!session) return;
  try {
    const { muted } = await call('PUT', `/v1/targets/${encodeURIComponent(session.id)}/mute`, { muted: !project.muted });
    for (const target of project.sessions) {
      const known = state.targets.get(target.id);
      if (known) state.targets.set(target.id, { ...known, muted });
    }
  } catch (error) {
    window.alert(`Could not change the notifications: ${asText(error.message)}`);
  }
  render();
}

// -- sharing a project ------------------------------------------------------------
//
// On one of your own projects' page: who it's shared with, and a form to share
// it with a person or one of your teams. On a project shared with you: who
// shared it, and Leave.

const sameRoot = (one, other) => asText(one).toLowerCase() === asText(other).toLowerCase();

function drawSharing(project) {
  const box = el('div', { class: 'sharing' });
  fillSharing(box, project);
  return box;
}

async function fillSharing(box, project) {
  let shares;
  let teams;
  try {
    [shares, teams] = await Promise.all([call('GET', '/v1/shares', undefined, true), call('GET', '/v1/teams', undefined, true)]);
  } catch {
    box.replaceChildren();  // This sign-in can't manage shares: nothing to show.
    return;
  }
  if (project.owner) {
    const mine = shares.received.filter(one => one.owner === project.owner && one.project === project.name && one.person);
    box.replaceChildren(...mine.map(one => el('button', {
      type: 'button', class: 'quiet', text: 'Leave this shared project',
      onclick: async () => {
        if (!window.confirm(`Stop seeing ${project.label}?`)) return;
        await call('POST', `/v1/shares/${encodeURIComponent(one.id)}/remove`).catch(() => undefined);
        await loadAll();
        showProject(null);
      },
    })));
    return;
  }
  const given = shares.given.filter(one => one.machine === project.machine && sameRoot(one.root, project.root));
  const list = given.length
    ? el('ul', { class: 'share-list' }, given.map(one => el('li', {}, [
      el('span', { text: one.person ? one.person : `team ${asText(one.team)}` }),
      el('span', { class: 'muted', text: one.stakeholder ? 'stakeholder: its stakeholder questions only'
        : !one.canAnswer ? 'sees' : one.straightThrough ? 'answers, straight through' : 'answers, with your OK' }),
      el('button', {
        type: 'button', class: 'quiet', text: 'Remove',
        onclick: async () => {
          if (!window.confirm(`Stop sharing ${project.name} with ${one.person || `team ${one.team}`}?`)) return;
          await call('POST', `/v1/shares/${encodeURIComponent(one.id)}/remove`).catch(() => undefined);
          fillSharing(box, project);
        },
      }),
    ])))
    : el('p', { class: 'muted', text: 'Not shared with anyone.' });
  const error = el('p', { class: 'error', role: 'alert' });
  const form = el('form', {
    class: 'share-form',
    onsubmit: async event => {
      event.preventDefault();
      const fields = event.target.elements;
      const who = fields.who.value;
      const stakeholder = fields.stakeholder.checked;
      const body = { machine: project.machine, root: project.root, canAnswer: !stakeholder && fields.answer.checked,
        straightThrough: !stakeholder && fields.answer.checked && fields.through.checked, stakeholder };
      if (who.startsWith('team:')) body.team = Number(who.slice(5));
      else body.person = fields.person.value.trim();
      if (!body.team && !body.person) return;
      try {
        await call('POST', '/v1/shares', body);
        fillSharing(box, project);
      } catch (failure) {
        error.textContent = asText(failure.message);
      }
    },
  }, [
    el('select', { name: 'who', 'aria-label': 'Share with' }, [
      el('option', { value: 'person', text: 'A person, by name' }),
      ...teams.teams.map(team => el('option', { value: `team:${team.id}`, text: `Team: ${team.name}` })),
    ]),
    el('input', { name: 'person', type: 'text', placeholder: 'Their name on this server', 'aria-label': 'Person', autocomplete: 'off' }),
    el('label', { class: 'check' }, [el('input', { name: 'answer', type: 'checkbox' }), ' Can answer']),
    el('label', { class: 'check' }, [el('input', { name: 'through', type: 'checkbox' }), ' Answers go straight to Claude (no OK from you)']),
    el('label', { class: 'check' }, [el('input', { name: 'stakeholder', type: 'checkbox' }),
      ' As a stakeholder instead: they see and answer this project\'s stakeholder questions only']),
    el('button', { type: 'submit', text: 'Share' }),
  ]);
  const approval = el('label', { class: 'check' }, [el('input', { type: 'checkbox', 'aria-label': 'Standing approval' }),
    ' Send this project\'s stakeholder questions without asking me first']);
  const session = project.sessions && project.sessions[0];
  const discord = el('div', { class: 'discord' });
  if (session) {
    const path = `/v1/targets/${encodeURIComponent(session.id)}/stakeholder-settings`;
    const box2 = approval.querySelector('input');
    call('GET', path, undefined, true).then(settings => {
      box2.checked = !settings.approveEach;
      drawDiscord(discord, path, settings, error);
    }).catch(() => { approval.hidden = true; });
    box2.addEventListener('change', () => call('PUT', path, { approveEach: !box2.checked }).catch(failure => {
      error.textContent = asText(failure.message);
      box2.checked = !box2.checked;
    }));
  }
  fill(box,
    el('h3', { text: 'Shared with' }), list, form, error, session ? approval : null, session ? discord : null,
    el('p', { class: 'hint', text: 'They see this project\'s questions and tasks, not your machine or folders. An answer from them is a prompt to your Claude: it waits for your OK unless you let it straight through.' }),
  );
}

function drawProject(project) {
  const count = project.sessions.reduce((sum, one) => sum + one.items.length, 0);
  const several = project.sessions.length > 1;
  const banner = state.view.project ? null : el('button', {
    type: 'button',
    class: `project-banner pc-${colorOf(project.key)}`,
    title: `Show only ${project.label}`,
    onclick: () => showProject(project.key),
  }, [el('span', { class: 'project-name', text: project.label }), el('span', { class: 'count', text: `${count}` })]);
  return el('section', { class: 'project' }, [banner, ...project.sessions.map(one => drawTarget(one.target, one.items, several))]);
}

// A project's own page is an address, so it can be bookmarked and shared:
// /docket?project=<machine>|<folder>.
function showProject(key) {
  state.view.project = key;
  const address = new URL(location.href);
  if (key) address.searchParams.set('project', key.replace('\u0001', '|'));
  else address.searchParams.delete('project');
  history.pushState(null, '', address.pathname + address.search);
  window.scrollTo(0, 0);
  render();
}

function readProjectFromAddress() {
  const given = new URLSearchParams(location.search).get('project');
  state.view.project = given ? given.replace('|', '\u0001') : null;
}

const VIEW_STORE = 'docket.view';
function saveView() {
  const { kind, hideMoved, hideDeferred, openAll } = state.view;
  try {
    localStorage.setItem(VIEW_STORE, JSON.stringify({ kind, hideMoved, hideDeferred, openAll }));
  } catch {
    // Kept for this visit only.
  }
}
function loadView() {
  try {
    const kept = JSON.parse(localStorage.getItem(VIEW_STORE) || '{}');
    if (['all', 'question', 'task'].includes(kept.kind)) state.view.kind = kept.kind;
    if (typeof kept.hideMoved === 'boolean') state.view.hideMoved = kept.hideMoved;
    if (typeof kept.hideDeferred === 'boolean') state.view.hideDeferred = kept.hideDeferred;
    if (typeof kept.openAll === 'boolean') state.view.openAll = kept.openAll;
  } catch {
    // Defaults, then.
  }
  $('hide-moved').checked = state.view.hideMoved;
  $('hide-deferred').checked = state.view.hideDeferred;
  $('open-all').checked = state.view.openAll;
}

function drawTarget(target, shownItems, several = true) {
  const items = shownItems || (Array.isArray(target.items) ? target.items : []);
  const where = [asText(target.machine), asText(target.repoRoot || target.root)].filter(Boolean).join(' · ');
  // A project's only session needs no heading of its own, unless it ended.
  const children = (!several && !target.endedAt) ? [] : [
    el('h3', { class: 'session-head' }, [
      el('span', { text: target.name || target.id }),
      el('span', { class: 'where', text: where + (target.endedAt ? ' · ended' : '') }),
    ]),
  ];
  const seen = new Set();
  for (const item of items) {
    const group = asText((item.meta || {}).group);
    if (!group) {
      children.push(card(target, item));
    } else if (!seen.has(group)) {
      seen.add(group);
      children.push(drawGroup(target, group, items.filter(one => asText((one.meta || {}).group) === group)));
    }
  }
  return el('section', { class: `session${target.endedAt ? ' ended' : ''}` }, children);
}

function drawHeld(response) {
  const target = state.targets.get(response.target);
  const item = target && (target.items || []).find(one => one.id === response.item);
  const key = `review/${response.id}`;
  const busy = state.busy.has(key);
  const send = response.conflict === 'moved_on' ? 'Send as a correction'
    : (response.conflict === 'gone' || response.conflict === 'rejected' || !item) ? 'Send as a follow-up'
      : 'Send anyway';
  const refusal = state.errors.get(key);
  return el('article', { class: 'held' }, [
    target ? projectPill(projectOf(target)) : null,
    el('p', { class: 'title' }, [el('span', { class: 'item-id', text: asText(response.item) }),
      item ? asText(item.title) : '(no longer queued)']),
    el('p', { class: 'muted', text: [target ? target.name : 'A session',
      response.person && response.person !== state.me ? `answered by ${asText(response.person)}` : null,
      asText(response.client), ago(response.receivedAt)].filter(Boolean).join(' · ') }),
    el('p', { class: 'text', text: `Said: ${said(response)}` }),
    response.reason ? el('p', { class: 'note warn', text: asText(response.reason) }) : null,
    el('div', { class: 'row' }, [
      el('button', { type: 'button', disabled: busy, text: send, onclick: () => resolve(response, 'send') }),
      el('button', { type: 'button', class: 'quiet', disabled: busy, text: 'Dismiss', onclick: () => resolve(response, 'dismiss') }),
    ]),
    refusal ? el('p', { class: 'note bad', role: 'alert', text: refusal }) : null,
  ]);
}

function render() {
  // The connect and keys pages show their own forms, not the queue.
  if (!connected() || onConnectPage() || onKeysPage()) return;
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.focus : null;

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
  $('sessions').replaceChildren(...shown.map(drawProject));
  const anything = withItems.length > 0 || state.review.length > 0 || state.stakeholder.length > 0;
  $('empty').hidden = anything;
  $('no-match').hidden = !anything || shown.length > 0 || review.length > 0;
  $('filters').hidden = withItems.length === 0;

  const live = new Set(withItems.flatMap(target => target.items.map(item => keyOf(target.id, item.id))));
  for (const key of state.cards.keys()) if (!live.has(key)) state.cards.delete(key);

  if (focused) {
    const again = document.querySelector(`[data-focus="${CSS.escape(focused)}"]`);
    if (again && again !== document.activeElement) again.focus();
  }
  showLinked();
}

// -- signing in -----------------------------------------------------------------

// Why a sign-in through a provider came back without signing in, by the code
// the server put in the address. Only these words are shown: never text
// taken from the address itself.
const SIGN_IN_FAILURES = {
  failed: 'That sign-in did not check out. Try again.',
  'unknown-email': 'You signed in, but nobody here has that email. The server\'s admin can add it with eponine person email.',
  'provider-unavailable': 'The identity provider could not be reached just now. Try again shortly.',
};

async function offerSignInMethods() {
  try {
    const methods = await fetch('/v1/signin/methods', { cache: 'no-store', credentials: 'omit' }).then(r => r.json());
    if (typeof methods.oidc === 'string' && methods.oidc) {
      $('oidc-link').textContent = `Sign in with ${methods.oidc}`;
      $('oidc').hidden = false;
    }
  } catch {
    // The password form is there either way.
  }
}

function signOut(why) {
  if (state.stream) state.stream.abort();
  state.live = false;
  state.stream = null;
  state.key = null;
  state.signedIn = false;
  try {
    localStorage.removeItem(KEY_STORE);
  } catch {
    // Storage may be off; nothing was kept then.
  }
  // Nothing of the person's stays, on screen or behind it: the next to use
  // this browser may be someone else.
  for (const kept of [state.targets, state.latest, state.drafts, state.busy, state.errors, state.cards, state.opened]) {
    kept.clear();
  }
  state.review = [];
  state.stakeholder = [];
  state.stakeholderDrawn = null;
  state.headFor = null;
  state.signing = null;
  state.signingReady = null;
  state.me = null;
  state.view.search = '';
  $('search').value = '';
  for (const id of ['sessions', 'review-list', 'stakeholder-list', 'project-head', 'project-chips']) $(id).replaceChildren();
  for (const id of ['review', 'stakeholder', 'filters', 'project-head', 'no-match', 'empty']) $(id).hidden = true;
  $('forget').hidden = true;
  $('nav').hidden = true;
  $('who').textContent = '';
  document.title = 'Docket';
  $('connect').hidden = true;
  $('keys').hidden = true;
  $('notify').hidden = true;
  $('key-list').replaceChildren();
  hideNewKey();
  $('signin').hidden = false;
  offerSignInMethods();
  const failure = new URLSearchParams(location.search).get('signin');
  $('signin-error').textContent = why || SIGN_IN_FAILURES[failure] || '';
  showLink('', 'Not connected');
}

async function signIn(key) {
  state.key = key;
  state.signedIn = false;
  $('signin-error').textContent = '';
  try {
    await loadAll();
  } catch (error) {
    if (error instanceof Refused && error.status === 403) {
      signOut('This key cannot see a docket. Use a client key with the see scope (and answer, to answer).');
    } else if (state.key) {
      signOut(`Could not reach the server: ${error.message}`);
    }
    return false;
  }
  try {
    localStorage.setItem(KEY_STORE, key);
  } catch {
    // Kept for this visit only.
  }
  $('forget').textContent = 'Forget key';
  return opened();
}

// Signed in by password, or by a cookie still good from an earlier visit.
async function withCookie() {
  state.key = null;
  state.signedIn = true;
  try {
    await loadAll();
  } catch (error) {
    if (state.signedIn) signOut(`Could not reach the server: ${error.message}`);
    return false;
  }
  $('forget').textContent = 'Sign out';
  return opened();
}

// Whose docket this is, and on which server: a person may have more than one.
async function showWho() {
  try {
    const me = await call('GET', '/v1/me', undefined, true);
    state.me = asText(me.person);
    render();
    $('who').textContent = `${asText(me.person)} · ${location.host}`;
    document.title = `Docket · ${asText(me.person)} · ${location.host}`;
  } catch {
    $('who').textContent = location.host;
  }
}

function opened() {
  state.signingReady = readySigning();
  showWho();
  $('signin').hidden = true;
  $('forget').hidden = false;
  $('nav').hidden = onKeysPage();
  if (onKeysPage()) {
    showLink('live', 'Signed in');
    showKeys();
    return true;
  }
  if (onConnectPage()) {
    showLink('live', 'Signed in');
    showConnect();
    return true;
  }
  listen();
  showNotify();
  return true;
}

async function signInWithPassword(name, password) {
  $('signin-error').textContent = '';
  let answer;
  try {
    answer = await fetch('/v1/signin', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, password }),
      cache: 'no-store',
      credentials: 'same-origin',
      referrerPolicy: 'no-referrer',
    });
  } catch (error) {
    $('signin-error').textContent = `Could not reach the server: ${error.message}`;
    return;
  }
  if (!answer.ok) {
    let detail = '';
    try {
      detail = (await answer.json()).detail;
    } catch {
      detail = '';
    }
    $('signin-error').textContent = typeof detail === 'string' && detail ? `${detail}.` : `The server answered ${answer.status}.`;
    return;
  }
  await withCookie();
}

async function leave() {
  if (state.signedIn) {
    try {
      await call('POST', '/v1/signout', undefined, true);
    } catch {
      // Signed out here either way; the server's key lapses on its own.
    }
    signOut('Signed out.');
  } else {
    signOut('Forgotten. Paste a key to connect again.');
  }
}

// -- signing: this device's answers can be checked by the session ------------------
//
// The browser makes one ECDSA P-256 key pair and keeps it in IndexedDB; the
// private half can't be exported, even by this script. The public half is
// registered with the server at each sign-in, and each response is signed
// over the same text the server makes (eponine/signing.py): its fields,
// keys sorted, as JSON.stringify writes them. A session that has approved this
// device's fingerprint can then tell its answers from anything else.

const SIGNED_DEFAULTS = {
  choices: [], text: '', isDone: null, isDeferred: null, group: null, asCorrection: false, sentAt: null, nonce: null,
};

function base64Url(bytes) {
  let text = '';
  for (const byte of new Uint8Array(bytes)) text += String.fromCharCode(byte);
  return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function openKeyStore() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('docket', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('keys');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function keyPair() {
  const db = await openKeyStore();
  const kept = await new Promise((resolve, reject) => {
    const read = db.transaction('keys').objectStore('keys').get('signing');
    read.onsuccess = () => resolve(read.result);
    read.onerror = () => reject(read.error);
  });
  if (kept) return kept;
  const made = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign', 'verify']);
  await new Promise((resolve, reject) => {
    const write = db.transaction('keys', 'readwrite').objectStore('keys').put(made, 'signing');
    write.onsuccess = () => resolve();
    write.onerror = () => reject(write.error);
  });
  return made;
}

// Registered once per sign-in; until then, and wherever the browser can't
// sign (no WebCrypto outside https), responses go unsigned, as before.
async function readySigning() {
  state.signing = null;
  if (!window.crypto || !crypto.subtle || !window.indexedDB) return;
  try {
    const pair = await keyPair();
    const raw = await crypto.subtle.exportKey('raw', pair.publicKey);
    const { fingerprint } = await call('PUT', '/v1/signing-key', { publicKey: base64Url(raw) }, true);
    state.signing = { pair, fingerprint };
  } catch {
    state.signing = null;
  }
}

function signedText(target, item, fields) {
  const material = { ...SIGNED_DEFAULTS, ...fields, target, item };
  const names = ['action', 'asCorrection', 'choices', 'client', 'group', 'isDeferred', 'isDone', 'item',
    'itemRevision', 'nonce', 'sentAt', 'target', 'text'];
  const sorted = {};
  for (const name of names) sorted[name] = material[name] === undefined ? null : material[name];
  return JSON.stringify(sorted);
}

// An answer given the moment the page opens waits for this device's key to be
// registered, or it would go unsigned and the session couldn't tell whose it
// is. Not for ever: a server that doesn't say goes on without.
async function settleSigning() {
  let timer;
  await Promise.race([state.signingReady, new Promise(resolve => { timer = setTimeout(resolve, 8000); })]);
  clearTimeout(timer);
}

async function signed(target, item, fields) {
  await settleSigning();
  if (!state.signing) return fields;
  const nonce = base64Url(crypto.getRandomValues(new Uint8Array(18)));
  const body = { ...SIGNED_DEFAULTS, ...fields, nonce };
  const text = signedText(target, item, body);
  const signature = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, state.signing.pair.privateKey,
    new TextEncoder().encode(text));
  return { ...body, signature: { key: state.signing.fingerprint, value: base64Url(signature) } };
}

// Sending a held response on is signed too, over what will go out: a
// follow-up when its item is gone or the session refused it, against the
// item's revision now, as a correction. If that has changed by the time it
// arrives, the server says so, and the person looks again.
async function signedResend(response) {
  await settleSigning();
  const target = state.targets.get(response.target);
  const item = target && Array.isArray(target.items) ? target.items.find(one => one.id === response.item) : null;
  const body = response.body || {};
  const fields = {
    action: !item || response.conflict === 'rejected' ? 'followup' : response.action,
    itemRevision: item ? item.revision : response.itemRevision,
    client: response.client,
    choices: body.choices ?? [],
    text: body.text ?? '',
    isDone: body.isDone ?? null,
    isDeferred: body.isDeferred ?? null,
    group: body.group ?? null,
    asCorrection: true,
    sentAt: Date.now() / 1000,
  };
  const made = await signed(response.target, response.item, fields);
  if (!made.signature) return { decision: 'send' };
  return { decision: 'send', sentAt: made.sentAt, nonce: made.nonce, signature: made.signature };
}

// -- notifications on this device -------------------------------------------------

const PUSH_TEXT = 'docket.pushText';
const PUSH_AT = 'docket.pushAt';
const canPush = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

function fromBase64Url(text) {
  const padded = text.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (text.length % 4)) % 4);
  return Uint8Array.from(atob(padded), char => char.charCodeAt(0));
}

async function pushSubscription() {
  const registration = await navigator.serviceWorker.getRegistration('/docket/');
  return registration ? registration.pushManager.getSubscription() : null;
}

async function showNotify() {
  if (!canPush() || onKeysPage() || onConnectPage()) return;
  $('notify').hidden = false;
  try {
    $('notify-text').checked = localStorage.getItem(PUSH_TEXT) === 'yes';
    const at = localStorage.getItem(PUSH_AT);
    if (['low', 'medium', 'high', 'blocked'].includes(at)) $('notify-at').value = at;
  } catch {
    $('notify-text').checked = false;
  }
  const subscription = await pushSubscription().catch(() => null);
  drawNotify(Boolean(subscription));
}

function drawNotify(on, words) {
  $('notify-toggle').textContent = on ? 'Turn off' : 'Turn on';
  $('notify-toggle').dataset.on = on ? 'yes' : 'no';
  $('notify-state').textContent = words ?? (on ? 'On for this device.' : 'Off for this device.');
}

async function sendSubscription(subscription) {
  const given = subscription.toJSON();
  const stored = await call('PUT', '/v1/push/subscription', {
    endpoint: given.endpoint,
    keys: { p256dh: given.keys.p256dh, auth: given.keys.auth },
    showText: $('notify-text').checked,
    notifyAt: $('notify-at').value,
  });
  if (stored && stored.notifyAt) $('notify-at').value = stored.notifyAt;
}

async function toggleNotify() {
  $('notify-toggle').disabled = true;
  try {
    if ($('notify-toggle').dataset.on === 'yes') {
      const subscription = await pushSubscription();
      if (subscription) {
        await call('POST', '/v1/push/unsubscribe', { endpoint: subscription.endpoint }).catch(() => undefined);
        await subscription.unsubscribe();
      }
      drawNotify(false);
      return;
    }
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      drawNotify(false, 'This browser was not allowed to show notifications. Allow them in its settings for this site.');
      return;
    }
    const registration = await navigator.serviceWorker.register('/docket/sw.js', { scope: '/docket/' });
    await navigator.serviceWorker.ready;
    const { publicKey } = await call('GET', '/v1/push/key');
    const subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: fromBase64Url(publicKey),
    });
    await sendSubscription(subscription);
    drawNotify(true);
  } catch (error) {
    drawNotify(false, `Could not turn notifications on: ${asText(error.message)}`);
  } finally {
    $('notify-toggle').disabled = false;
  }
}

async function changeNotifyText() {
  try {
    localStorage.setItem(PUSH_TEXT, $('notify-text').checked ? 'yes' : 'no');
    localStorage.setItem(PUSH_AT, $('notify-at').value);
  } catch {
    // Kept for this visit only.
  }
  const subscription = await pushSubscription().catch(() => null);
  if (subscription) {
    try {
      await sendSubscription(subscription);
      drawNotify(true);
    } catch (error) {
      drawNotify(true, `Could not change it: ${asText(error.message)}`);
    }
  }
}

// -- the person's keys: the page at /docket/keys ------------------------------------

const onKeysPage = () => location.pathname.replace(/\/+$/, '') === '/docket/keys';

const KIND_WORDS = {
  session: 'Claude Code on a machine',
  see: 'sees the docket',
  answer: 'sees and answers',
};

function describeKey(key) {
  if (key.kind === 'session') return KIND_WORDS.session;
  return key.scopes.includes('answer') ? KIND_WORDS.answer : KIND_WORDS.see;
}

function when(at) {
  const ms = toMillis(at);
  return ms === null ? '' : new Date(ms).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

async function showKeys() {
  $('keys').hidden = false;
  $('keys-error').textContent = '';
  await state.signingReady;
  const fingerprint = state.signing ? state.signing.fingerprint : null;
  $('signing-print').textContent = fingerprint
    ? `This device signs its answers. Its fingerprint: ${fingerprint}. Approve it in Claude Code before you answer, and check the fingerprint there is the same.`
    : 'This device does not sign its answers yet (it needs https, or this computer).';
  let listed;
  try {
    listed = await call('GET', '/v1/keys');
  } catch (error) {
    $('keys-error').textContent = error instanceof Refused && error.status === 403
      ? 'This sign-in cannot manage keys: it needs to be able to see and answer.'
      : asText(error.message);
    return;
  }
  showTeams();
  const live = listed.keys.filter(key => !key.revokedAt);
  const gone = listed.keys.filter(key => key.revokedAt);
  $('key-list').replaceChildren(
    ...live.map(drawKey),
    gone.length ? el('details', { class: 'revoked' }, [
      el('summary', { text: `${gone.length} revoked` }),
      ...gone.map(drawKey),
    ]) : null,
  );
}

function drawKey(key) {
  const facts = [describeKey(key)];
  facts.push(key.lastUsedAt ? `used ${ago(key.lastUsedAt)}` : 'never used');
  if (key.revokedAt) facts.push(`revoked ${when(key.revokedAt)}`);
  else if (key.expiresAt) facts.push(`expires ${when(key.expiresAt)}`);
  return el('div', { class: `key-row${key.isThisKey ? ' this' : ''}` }, [
    el('div', { class: 'key-text' }, [
      el('strong', { text: key.label }),
      key.isThisKey ? el('span', { class: 'chip', text: 'this browser' }) : null,
      el('div', { class: 'hint', text: facts.join(' · ') }),
    ]),
    key.revokedAt ? null : el('button', {
      class: 'quiet', type: 'button', text: 'Revoke', onclick: () => revokeKey(key),
    }),
  ]);
}

// -- teams, on the keys page ------------------------------------------------------------

async function showTeams() {
  $('teams-error').textContent = '';
  let listed;
  try {
    listed = await call('GET', '/v1/teams');
  } catch (error) {
    $('teams-error').textContent = asText(error.message);
    return;
  }
  $('teams-part').hidden = listed.teams.length === 0;
  $('team-list').replaceChildren(...listed.teams.map(drawTeam));
}

function drawTeam(team) {
  const keeps = team.retentionDays ? `keeps ${team.retentionDays} days` : "keeps the server's default";
  const members = team.members.map(member => el('li', {}, [
    el('span', { text: member.name }),
    member.admin ? el('span', { class: 'chip', text: 'admin' }) : null,
    team.admin ? el('button', {
      class: 'quiet', type: 'button', text: member.admin ? 'Make member' : 'Make admin',
      onclick: () => teamCall(team, 'PUT', 'members', { person: member.name, admin: !member.admin }),
    }) : null,
    team.admin ? el('button', {
      class: 'quiet', type: 'button', text: 'Remove',
      onclick: () => window.confirm(`Remove ${member.name} from ${team.name}?`)
        && teamCall(team, 'POST', 'members/remove', { person: member.name }),
    }) : null,
  ]));
  const adminTools = team.admin ? el('form', {
    class: 'team-add',
    onsubmit: event => {
      event.preventDefault();
      const name = event.target.elements.person.value.trim();
      if (name) teamCall(team, 'PUT', 'members', { person: name, admin: false });
    },
  }, [
    el('input', { name: 'person', type: 'text', placeholder: 'Add a person by name', autocomplete: 'off', 'aria-label': `Add a person to ${team.name}` }),
    el('button', { type: 'submit', text: 'Add' }),
    el('select', {
      'aria-label': `How long ${team.name} keeps what is settled`,
      onchange: event => teamCall(team, 'PUT', 'retention', { days: event.target.value ? Number(event.target.value) : null }),
    }, [['', "Server's default"], ['30', '30 days'], ['90', '90 days'], ['365', 'A year'], ['1095', 'Three years']]
      .map(([value, words]) => el('option', {
        value, text: words, selected: String(team.retentionDays ?? '') === value,
      }))),
  ]) : el('button', {
    class: 'quiet', type: 'button', text: 'Leave this team',
    onclick: () => window.confirm(`Leave ${team.name}?`) && leaveTeam(team),
  });
  return el('div', { class: 'team' }, [
    el('div', {}, [el('strong', { text: team.name }), team.admin ? el('span', { class: 'chip', text: 'you admin it' }) : null]),
    el('div', { class: 'hint', text: keeps }),
    el('ul', { class: 'members' }, members),
    adminTools,
  ]);
}

async function teamCall(team, method, path, body) {
  $('teams-error').textContent = '';
  try {
    await call(method, `/v1/teams/${encodeURIComponent(team.id)}/${path}`, body);
  } catch (error) {
    $('teams-error').textContent = asText(error.message);
  }
  showTeams();
}

async function leaveTeam(team) {
  let me;
  try {
    me = await call('GET', '/v1/me');
  } catch (error) {
    $('teams-error').textContent = asText(error.message);
    return;
  }
  teamCall(team, 'POST', 'members/remove', { person: me.person });
}

async function revokeKey(key) {
  const warning = key.isThisKey
    ? `Revoke "${key.label}"? It is the key this browser uses: you will be signed out here.`
    : `Revoke "${key.label}"? Whatever holds it stops working at once. This cannot be undone.`;
  if (!window.confirm(warning)) return;
  $('keys-error').textContent = '';
  try {
    await call('POST', `/v1/keys/${encodeURIComponent(key.id)}/revoke`);
  } catch (error) {
    $('keys-error').textContent = asText(error.message);
    return;
  }
  if (key.isThisKey) {
    signOut('Signed out: this browser\'s key was revoked.');
    return;
  }
  showKeys();
}

async function issueKey() {
  const label = $('key-label').value.trim();
  const choice = $('key-kind').value;
  const days = $('key-days').value;
  if (!label) return;
  const body = choice === 'session'
    ? { label, kind: 'session', scopes: [] }
    : { label, kind: 'client', scopes: choice === 'answer' ? ['see', 'answer'] : ['see'] };
  if (days) body.expiresInDays = Number(days);
  $('keys-error').textContent = '';
  let made;
  try {
    made = await call('POST', '/v1/keys', body);
  } catch (error) {
    $('keys-error').textContent = asText(error.message);
    return;
  }
  $('key-label').value = '';
  $('key-secret').value = made.key;
  $('key-made').hidden = false;
  $('key-form').hidden = true;
  $('key-secret').select();
  showKeys();
}

// The new key leaves the page as soon as the person is done with it.
function hideNewKey() {
  $('key-secret').value = '';
  $('key-made').hidden = true;
  $('key-form').hidden = false;
  $('key-copy').textContent = 'Copy';
}

async function copyNewKey() {
  try {
    await navigator.clipboard.writeText($('key-secret').value);
    $('key-copy').textContent = 'Copied';
  } catch {
    $('key-secret').select();
    $('key-copy').textContent = 'Select and copy it';
  }
}

// -- signing in a machine: the page at /docket/connect ---------------------------

const onConnectPage = () => location.pathname.replace(/\/+$/, '') === '/docket/connect';

function showConnect() {
  $('connect').hidden = false;
  $('connect-request').hidden = true;
  $('connect-result').textContent = '';
  $('connect-error').textContent = '';
  const given = new URLSearchParams(location.search).get('code');
  if (given && !$('user-code').value) {
    $('user-code').value = given;
    lookUpCode();
  }
}

async function lookUpCode() {
  const code = $('user-code').value.trim();
  $('connect-request').hidden = true;
  $('connect-result').textContent = '';
  $('connect-error').textContent = '';
  if (!code) return;
  try {
    const request = await call('GET', `/v1/device/${encodeURIComponent(code)}`);
    $('connect-label').textContent = asText(request.label);
    $('connect-may').textContent = request.kind === 'session'
      ? 'It may publish a Claude Code session\'s questions and take your answers to them.'
      : request.scopes.includes('answer')
        ? 'It may see your docket and answer it, as you.'
        : 'It may see your docket, not answer it.';
    $('connect-request').hidden = false;
  } catch (error) {
    $('connect-error').textContent = error instanceof Refused && error.status === 403
      ? 'This sign-in cannot let a machine in: it needs to be able to answer.'
      : asText(error.message);
  }
}

async function decideCode(approve) {
  const code = $('user-code').value.trim();
  $('connect-error').textContent = '';
  try {
    await call('POST', '/v1/device/decide', { userCode: code, approve });
    $('connect-request').hidden = true;
    $('user-code').value = '';
    $('connect-result').textContent = approve
      ? 'Approved. The machine is signed in; it says so within a few seconds.'
      : 'Refused. The machine was not let in.';
  } catch (error) {
    $('connect-error').textContent = asText(error.message);
  }
}

// The page's colours: follow the device (auto), or always dark or light.
// Kept on each device, as the filters are.
const THEME_STORE = 'docket.theme';
const THEMES = ['auto', 'dark', 'light'];
function applyTheme(theme) {
  if (theme === 'auto') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  $('theme').textContent = `Theme: ${theme}`;
}
function currentTheme() {
  try {
    const kept = localStorage.getItem(THEME_STORE);
    return THEMES.includes(kept) ? kept : 'auto';
  } catch {
    return 'auto';
  }
}
function nextTheme() {
  const theme = THEMES[(THEMES.indexOf(currentTheme()) + 1) % THEMES.length];
  try {
    localStorage.setItem(THEME_STORE, theme);
  } catch {
    // This visit only.
  }
  applyTheme(theme);
}

document.addEventListener('DOMContentLoaded', () => {
  applyTheme(currentTheme());
  $('theme').addEventListener('click', () => nextTheme());
  $('signin-form').addEventListener('submit', event => {
    event.preventDefault();
    const key = $('key').value.trim();
    $('key').value = '';
    if (key) signIn(key);
  });
  $('password-form').addEventListener('submit', event => {
    event.preventDefault();
    const name = $('name').value.trim();
    const password = $('password').value;
    $('password').value = '';
    if (name && password) signInWithPassword(name, password);
  });
  $('connect-form').addEventListener('submit', event => {
    event.preventDefault();
    lookUpCode();
  });
  $('key-form').addEventListener('submit', event => {
    event.preventDefault();
    issueKey();
  });
  $('key-copy').addEventListener('click', () => copyNewKey());
  $('notify-toggle').addEventListener('click', () => toggleNotify());
  loadView();
  readProjectFromAddress();
  openLinked(location.hash);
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
  window.addEventListener('popstate', () => { readProjectFromAddress(); render(); });
  let typing = null;
  $('search').addEventListener('input', event => {
    state.view.search = event.target.value;
    clearTimeout(typing);
    typing = setTimeout(render, 120);
  });
  for (const button of document.querySelectorAll('.segmented button')) {
    button.addEventListener('click', () => { state.view.kind = button.dataset.kind; saveView(); render(); });
  }
  $('hide-moved').addEventListener('change', event => { state.view.hideMoved = event.target.checked; saveView(); render(); });
  $('hide-deferred').addEventListener('change', event => { state.view.hideDeferred = event.target.checked; saveView(); render(); });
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
  $('open-all').addEventListener('change', event => { state.view.openAll = event.target.checked; saveView(); render(); });
  $('clear-filters').addEventListener('click', () => {
    state.view = { ...state.view, kind: 'all', search: '', hideMoved: false, hideDeferred: false };
    $('search').value = '';
    $('hide-moved').checked = false;
    $('hide-deferred').checked = false;
    saveView();
    showProject(null);
  });
  $('notify-text').addEventListener('change', () => changeNotifyText());
  $('notify-at').addEventListener('change', () => changeNotifyText());
  $('key-done').addEventListener('click', () => hideNewKey());
  $('connect-approve').addEventListener('click', () => decideCode(true));
  $('connect-refuse').addEventListener('click', () => decideCode(false));
  $('forget').addEventListener('click', () => leave());
  // Times like "5 min ago" move on even when nothing else does.
  setInterval(() => { if (connected() && !onConnectPage() && !onKeysPage()) render(); }, 60000);

  let kept = null;
  try {
    kept = localStorage.getItem(KEY_STORE);
  } catch {
    kept = null;
  }
  if (kept) {
    signIn(kept);
    return;
  }
  // A cookie from an earlier sign-in may still be good: ask who it is.
  state.signedIn = true;
  call('GET', '/v1/me', undefined, true)
    .then(() => withCookie())
    .catch(() => signInWithAccess());
});

// Behind Cloudflare Access, Cloudflare has already signed the person in: the
// server checks its token and signs this browser in without a password. Where
// the server doesn't use Access, or Access signed in nobody it knows, the
// password form is shown, with the reason if there is one worth telling.
async function signInWithAccess() {
  const fallback = onConnectPage() ? 'Sign in first, then type the code.' : '';
  let answer;
  try {
    answer = await fetch('/v1/signin/access', {
      method: 'POST',
      cache: 'no-store',
      credentials: 'same-origin',
      referrerPolicy: 'no-referrer',
    });
  } catch {
    signOut(fallback);
    return;
  }
  if (answer.ok) {
    await withCookie();
    return;
  }
  let detail = '';
  if (answer.status === 403 || answer.status === 503) {
    try {
      detail = (await answer.json()).detail;
    } catch {
      detail = '';
    }
  }
  signOut(typeof detail === 'string' && detail ? `${detail}.` : fallback);
}
