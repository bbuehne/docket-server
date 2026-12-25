// Everything a person has stored here: why each is kept, when it goes, and
// keeping it longer or deleting it now. Names and titles came from a tool and
// are shown as text only.

const TICKET = 'havresac.ticket';
const $ = id => document.getElementById(id);

// The ticket comes after the # and is taken out of the address at once, so it
// is in no bookmark and no history.
let ticket = decodeURIComponent(location.hash.slice(1));
if (ticket) {
  sessionStorage.setItem(TICKET, ticket);
  history.replaceState(null, '', '/stored');
} else {
  ticket = sessionStorage.getItem(TICKET) || '';
}

function el(tag, props, children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name === 'text') node.textContent = String(value);
    else if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? '' : String(value));
  }
  node.append(...[].concat(children || []).filter(Boolean));
  return node;
}

function size(bytes) {
  // Counted in 1024s, as the limits in Havresac's settings are.
  const [KB, MB, GB] = [1024, 1024 ** 2, 1024 ** 3];
  if (bytes < MB) return `${Math.max(bytes ? 1 : 0, Math.round(bytes / KB))} KB`;
  if (bytes < GB) return `${Number((bytes / MB).toFixed(bytes < 10 * MB ? 1 : 0))} MB`;
  return `${Number((bytes / GB).toFixed(1))} GB`;
}

const day = seconds => new Date(seconds * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });

const WHY = {
  waiting: 'A question or task is waiting on it.',
  settled: 'What it was for is settled.',
  shared: 'Shared by itself.',
  kept: 'You are keeping it longer.',
};
const STATES = { waiting: ' (still arriving)', refused: ' (refused)', gone: ' (deleted)' };

function problem(words) {
  $('problem').textContent = words;
  $('problem').hidden = !words;
}

async function call(method, path, body) {
  let answer;
  try {
    answer = await fetch(path, {
      method,
      headers: { Authorization: `Bearer ${ticket}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      cache: 'no-store',
      credentials: 'omit',
    });
  } catch {
    throw new Error("The server can't be reached just now.");
  }
  const said = await answer.json().catch(() => ({}));
  if (answer.status === 401 || answer.status === 403) {
    $('list').replaceChildren();
    $('template-list').replaceChildren();
    $('templates').hidden = true;
    $('used').textContent = '';
    throw new Error('This page has been open too long, or was not opened from your docket. Open it again from Files there.');
  }
  if (!answer.ok) throw new Error(typeof said.detail === 'string' ? said.detail : `The server answered ${answer.status}.`);
  return said;
}

async function change(card, method, path, body) {
  for (const control of card.querySelectorAll('button, input')) control.disabled = true;
  try {
    await call(method, path, body);
    await load();
  } catch (error) {
    problem(error.message);
    for (const control of card.querySelectorAll('button, input')) control.disabled = false;
  }
}

function draw(one, longerDays, noticeDays) {
  const keep = body => () => change(card, 'POST', `/v1/stored/${one.id}/keep`, body);
  const goes = one.goesAt === null ? 'Kept until you delete it.' : `Goes on ${day(one.goesAt)}.`;
  const from = [one.project, one.madeBy, `added ${day(one.madeAt)}`].filter(Boolean).join(' · ');
  const card = el('article', {}, [
    el('h2', { text: one.title }),
    el('p', { class: 'muted', text: from }),
    el('ul', {}, one.files.map(file => {
      const words = `${file.label || 'A file'}, ${size(file.size)}${STATES[file.state] || ''}`;
      return el('li', {}, file.state === 'ready' && file.type !== 'text/html'
        ? el('a', { href: `/f/${one.id}/${file.number}?t=${encodeURIComponent(ticket)}`, target: '_blank', rel: 'noopener noreferrer', text: words })
        : el('span', { text: words }));
    })),
    el('p', { text: `${WHY[one.reason] || ''} ${goes}` }),
    el('label', {}, [
      el('input', { type: 'checkbox', checked: one.notice, onchange: event => keep({ notice: event.target.checked })() }),
      el('span', { text: `Tell me ${noticeDays === 1 ? 'a day' : `${noticeDays} days`} before it goes` }),
    ]),
    el('div', { class: 'row' }, [
      ...longerDays.map(days => el('button', { type: 'button', text: `Keep ${days} more days`, onclick: keep({ keepDays: days }) })),
      el('button', { type: 'button', text: 'Keep until I delete it', disabled: one.keptForGood, onclick: keep({ keepForGood: true }) }),
      el('button', { type: 'button', class: 'delete', text: 'Delete now', onclick: () => {
        const waits = one.reason === 'waiting' ? ' A question or task still waiting for you uses it.' : '';
        if (window.confirm(`Delete "${one.title}" now? This can't be undone.${waits}`)) change(card, 'DELETE', `/v1/stored/${one.id}`);
      } }),
    ]),
  ]);
  return card;
}

function drawTemplate(one) {
  const path = `/v1/stored/templates/${one.id}`;
  const name = el('input', { type: 'text', maxlength: 80, 'aria-label': 'Name', value: one.name });
  const about = el('input', { type: 'text', maxlength: 500, 'aria-label': 'What it is for', value: one.about, placeholder: 'What it is for' });
  const now = one.versions.find(version => version.number === one.version);
  const card = el('article', {}, [
    el('div', { class: 'row' }, [name, about, el('button', { type: 'button', text: 'Save', onclick: () => {
      if (name.value.trim()) change(card, 'POST', path, { name: name.value.trim(), about: about.value.trim() });
    } })]),
    el('p', { class: 'muted', text: `In use: version ${one.version}, kept ${day(now.madeAt)}, ${size(now.size)}` }),
    el('div', { class: 'row' }, [
      ...one.versions.filter(version => version !== now).map(version => el('button', { type: 'button',
        text: `Use version ${version.number} (${day(version.madeAt)})`, onclick: () => change(card, 'POST', path, { version: version.number }) })),
      el('button', { type: 'button', class: 'delete', text: 'Delete the template', onclick: () => {
        if (window.confirm(`Delete the template "${one.name}", with all its versions? This can't be undone. Questions that use it lose their page.`)) change(card, 'DELETE', path);
      } }),
    ]),
  ]);
  return card;
}

async function load() {
  problem('');
  try {
    if (!ticket) throw new Error('Open this page from Files, at the bottom of your docket.');
    const all = await call('GET', '/v1/stored');
    $('used').textContent = all.bundles.length || all.templates.length
      ? `${size(all.usedBytes)} of ${size(all.totalBytes)} used. Deleting here removes the files for everyone.`
      : 'Nothing is stored.';
    $('templates').hidden = all.templates.length === 0;
    $('template-list').replaceChildren(...all.templates.map(drawTemplate));
    $('list').replaceChildren(...all.bundles.map(one => draw(one, all.longerDays, all.noticeDays)));
  } catch (error) {
    if ($('used').textContent === 'Fetching…') $('used').textContent = '';
    problem(error.message);
  }
}

load();
