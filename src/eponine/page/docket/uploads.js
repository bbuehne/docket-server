// Files that stakeholders send in under a question that asks for some. They go
// from this browser straight to Havresac, a piece at a time, with a ticket for
// that one file: what stops halfway goes on from there. Their sender and the
// question's owner see them; the owner ticks which ones Claude gets.

import { call, connected, session } from '../shared/api.js';
import { agoNode, asText, el, fill } from '../shared/dom.js';
import { drawFiles } from './files.js';
import { state } from './state.js';

const PIECE = 4 * 1024 * 1024;
// A phone that lost its signal gets it back, usually within minutes.
const WAITS = [1, 2, 5, 10, 20, 30, 30, 60, 60, 120];

const sending = new Map();  // question id -> { node, rows: [{ file, digest, node, isOver }], isBusy }
let taken = null;           // what Havresac takes from stakeholders, once asked

const isSendingAny = () => [...sending.values()].some(one => one.isBusy);
window.addEventListener('beforeunload', event => { if (isSendingAny()) event.preventDefault(); });

const pause = seconds => new Promise(resolve => { setTimeout(resolve, seconds * 1000); });
const hex = bytes => [...new Uint8Array(bytes)].map(one => one.toString(16).padStart(2, '0')).join('');
const megabytes = bytes => `${Math.round(bytes / 1024 ** 2)} MB`;

async function limits() {
  if (!taken) {
    const { address } = await call('GET', '/v1/files', undefined, true);
    const answer = await fetch(`${address}/v1/limits`, { credentials: 'omit', referrerPolicy: 'no-referrer' });
    taken = (await answer.json()).uploads;
  }
  return taken;
}

function entryOf(question) {
  let entry = sending.get(question.id);
  if (!entry) {
    entry = { node: el('div', { class: 'sending' }), rows: [], isBusy: false };
    sending.set(question.id, entry);
  }
  return entry;
}

// Signed out: what is on its way stops, and nothing of it stays.
export function forgetSending() {
  sending.clear();
}

// A file sent in, shown as any other file is.
function shown(question, upload) {
  return drawFiles({ id: 'u' }, { id: `${question.id}/${upload.id}`, kind: 'question', opensWith: { upload: upload.id }, content: { files: {
    bundle: upload.bundle, items: [{ label: upload.name, type: upload.type, size: upload.size, digest: upload.digest }] } } });
}

// For whoever it was sent to: what they sent, and more to add while it is open.
export function drawAdding(question, removing, again) {
  if (!question.wantsFiles) return null;
  const isOpen = question.state === 'out';
  const entry = entryOf(question);
  const inHand = entry.rows.filter(one => !one.isOver).map(one => one.digest);
  const mine = question.uploads.filter(one => !inHand.includes(one.digest));
  if (!isOpen && !mine.length) return null;
  const input = el('input', { type: 'file', multiple: true, hidden: true, 'aria-label': 'Files to add',
    onchange: event => { const files = [...event.target.files]; event.target.value = ''; add(question, files, again); } });
  // A phone offers what is taken, and makes of a photo a kind that is.
  const most = el('span');
  if (question.canUpload) limits().then(({ types, fileBytes }) => {
    input.setAttribute('accept', [...Object.keys(types).map(one => `.${one}`), ...new Set(Object.values(types))].join(','));
    most.textContent = `, up to ${megabytes(fileBytes)} each`;
  }).catch(() => undefined);
  return el('section', { class: 'sent-in', 'aria-label': 'Your files' }, [
    el('h3', { text: 'Your files' }),
    ...mine.map(upload => el('div', { class: 'sent' }, [
      upload.arrivedAt ? shown(question, upload)
        : el('p', { class: 'note warn', text: `${asText(upload.name)} never finished. Add the same file again, and it goes on from where it stopped.` }),
      isOpen ? removing(upload) : null,
    ])),
    entry.node,
    question.canUpload ? el('div', { class: 'row' }, [input, el('button', { type: 'button', text: 'Add files',
      'data-focus': `s${question.id}/add-files`, onclick: () => input.click() })]) : null,
    question.canUpload ? el('p', { class: 'hint' }, ['Pictures, recordings, videos, PDFs, and .txt or .log files', most,
      `. Only ${asText(question.owner)} sees them, and decides which ones Claude gets. Photos keep what is saved in them, such as where they were taken.`]) : null,
    isOpen && !question.canUpload ? el('p', { class: 'muted', text: `${asText(question.owner)} hasn't let you send files yet. Ask them to switch it on for you.` }) : null,
  ]);
}

// For its owner: everyone's, each with a tick box while it is open.
export function drawSentIn(question, ticked, tick) {
  if (!question.uploads.length) return null;
  const isOpen = question.state === 'out';
  return el('section', { class: 'sent-in', 'aria-label': 'Files they sent' }, [
    el('h3', { text: 'Files they sent' }),
    ...question.uploads.map(upload => el('div', { class: 'sent' }, [
      isOpen ? el('label', { class: 'check' }, [
        el('input', { type: 'checkbox', checked: ticked.includes(upload.id), 'data-focus': `s${question.id}/tick/${upload.id}`,
          'aria-label': `Pass on ${asText(upload.name)}`, onchange: event => tick(upload.id, event.target.checked) }),
        ` From ${asText(upload.person)}`]) : el('p', { class: 'muted', text: `From ${asText(upload.person)}` }),
      shown(question, upload),
      upload.passedOnAt ? el('p', { class: 'muted' }, ['Passed on to Claude ', agoNode(upload.passedOnAt)]) : null,
    ])),
    isOpen ? el('p', { class: 'hint', text: 'Claude gets the files you tick and pass on, and no others. Pass on what it needs before you close the question. The files aren\'t scanned for viruses.' }) : null,
  ]);
}

// One after the other, in the order they were chosen.
async function add(question, files, again) {
  const entry = entryOf(question);
  entry.rows = entry.rows.filter(one => !one.isOver);
  for (const file of files) entry.rows.push({ file, digest: null, node: el('div', { class: 'going', role: 'status' }, el('p', { class: 'muted', text: `${file.name}: waiting` })), isOver: false });
  fill(entry.node, ...entry.rows.map(one => one.node));
  if (entry.isBusy) return;
  entry.isBusy = true;
  const { ended } = session;
  const isHere = () => connected() && session.ended === ended;
  for (let row = entry.rows.find(one => !one.isOver); row && isHere(); row = entry.rows.find(one => !one.isOver)) {
    try {
      await send(question, row, isHere);
      row.node.remove();
    } catch (error) {
      fill(row.node, el('p', { class: 'note bad', role: 'alert', text: `${row.file.name}: ${asText(error.message)}` }));
    }
    row.isOver = true;
    // What is drawn of it depends on this, which the question doesn't say.
    state.stakeholderCards.delete(question.id);
    if (isHere()) await again();
  }
  entry.isBusy = false;
}

async function send(question, row, isHere) {
  const { file } = row;
  const { types, fileBytes } = await limits();
  const type = types[file.name.split('.').pop().toLowerCase()];
  const bar = el('progress', { max: '100', 'aria-label': `Sending ${file.name}` });
  const words = el('p', { class: 'muted' });
  const say = (text, part) => { words.textContent = `${file.name}: ${text}`; if (part !== undefined) bar.value = Math.round(part * 100); };
  if (!type) throw new Error('this kind of file isn\'t taken here.');
  if (file.size > fileBytes) throw new Error(`it is ${megabytes(file.size)}, and at most ${megabytes(fileBytes)} is taken.`);
  if (!file.size) throw new Error('it is empty.');
  if (!window.crypto || !crypto.subtle) throw new Error('this browser can only send files over https.');
  fill(row.node, words, bar);
  say('getting ready', 0);

  const count = Math.ceil(file.size / PIECE);
  const pieces = [];
  for (let at = 0; at < count; at += 1) pieces.push(await crypto.subtle.digest('SHA-256', await file.slice(at * PIECE, (at + 1) * PIECE).arrayBuffer()));
  row.digest = hex(await crypto.subtle.digest('SHA-256', await new Blob(pieces).arrayBuffer()));

  const path = `/v1/stakeholder-questions/${question.id}/uploads`;
  const start = () => trying(() => call('POST', path, { name: file.name.slice(-200), type, size: file.size, digest: row.digest }), say, isHere);
  let pass = await start();
  const put = (where, body, headers) => trying(async () => {
    const ask = () => fetch(`${pass.address}/v1/uploads/${pass.upload.bundle}${where}`, { method: 'PUT', body, cache: 'no-store',
      headers: { ...headers, Authorization: `Bearer ${pass.ticket}` }, credentials: 'omit', referrerPolicy: 'no-referrer' });
    let answer = await ask();
    if (answer.status === 401) {
      // Its few hours are over; whether it may go on is asked afresh.
      pass = await start();
      answer = await ask();
    }
    const said = await answer.json().catch(() => ({}));
    if (answer.ok) return said;
    const error = new Error(`${asText(said.detail) || `the file service answered ${answer.status}`}.`);
    error.status = answer.status;
    throw error;
  }, say, isHere);

  let { state: became, missing } = await put('', JSON.stringify({ pieces: pieces.map(hex) }), { 'Content-Type': 'application/json' });
  for (const piece of missing) {
    say('sending', (count - missing.length + missing.indexOf(piece)) / count);
    ({ state: became } = await put(`/pieces/${piece}`, file.slice(piece * PIECE, (piece + 1) * PIECE), { 'Content-Type': 'application/octet-stream' }));
  }
  if (became !== 'ready') {
    // Refused before, or deleted since: it starts over as a new one.
    await call('POST', `${path}/${pass.upload.id}/remove`);
    throw new Error('it is no longer there. Add it once more.');
  }
  say('almost there', 1);
  await trying(() => call('POST', `${path}/${pass.upload.id}/arrived`), say, isHere);
}

// Tried again while the connection, or the server, is away; not when it says no.
async function trying(what, say, isHere) {
  for (let turn = 0; ; turn += 1) {
    try {
      return await what();
    } catch (error) {
      if (!isHere() || turn >= WAITS.length || (error.status && error.status < 500 && error.status !== 429)) throw error;
      say('waiting for the connection');
      await pause(WAITS[turn]);
    }
  }
}
