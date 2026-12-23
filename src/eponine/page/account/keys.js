// The person's keys, at /docket/keys: what each is for, issuing one, revoking one.

import { call, Refused, session } from '../shared/api.js';
import { $, ago, asText, el, fill, toMillis } from '../shared/dom.js';
import { signOut } from '../shared/signin.js';
import { showTeams } from './teams.js';

const KIND_WORDS = {
  session: 'Claude Code on a machine',
  see: 'sees the docket',
  answer: 'sees and answers',
  'lists:publish': 'publishes issue lists, nothing else',
  'lists:read': 'reads issue lists, nothing else',
};

function describeKey(key) {
  if (key.kind === 'session') return KIND_WORDS.session;
  const lists = key.scopes.find(scope => scope.startsWith('lists:'));
  if (lists) return KIND_WORDS[lists];
  return key.scopes.includes('answer') ? KIND_WORDS.answer : KIND_WORDS.see;
}

function when(at) {
  const ms = toMillis(at);
  return ms === null ? '' : new Date(ms).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

export async function showKeys() {
  $('keys').hidden = false;
  $('keys-error').textContent = '';
  await session.signingReady;
  const fingerprint = session.signing ? session.signing.fingerprint : null;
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
  fill($('key-list'),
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

export async function issueKey() {
  const label = $('key-label').value.trim();
  const choice = $('key-kind').value;
  const days = $('key-days').value;
  if (!label) return;
  const body = choice === 'session'
    ? { label, kind: 'session', scopes: [] }
    : { label, kind: 'client', scopes: choice === 'answer' ? ['see', 'answer'] : [choice] };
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
export function hideNewKey() {
  $('key-secret').value = '';
  $('key-made').hidden = true;
  $('key-form').hidden = false;
  $('key-copy').textContent = 'Copy';
}

export async function copyNewKey() {
  try {
    await navigator.clipboard.writeText($('key-secret').value);
    $('key-copy').textContent = 'Copied';
  } catch {
    $('key-secret').select();
    $('key-copy').textContent = 'Select and copy it';
  }
}

// Signed out: no key's name, and above all no new key, stays on the page.
export function forgetKeys() {
  $('key-list').replaceChildren();
  $('signing-print').textContent = '';
  $('teams-part').hidden = true;
  $('team-list').replaceChildren();
  hideNewKey();
}
