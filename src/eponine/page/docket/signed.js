// Answers signed by this device, so a session can tell they are its person's.

import { session } from '../shared/api.js';
import { base64Url, settleSigning } from '../shared/signing.js';
import { state } from './state.js';

const SIGNED_DEFAULTS = {
  choices: [], text: '', isDone: null, isDeferred: null, group: null, asCorrection: false, sentAt: null, nonce: null,
};

function signedText(target, item, fields) {
  const material = { ...SIGNED_DEFAULTS, ...fields, target, item };
  const names = ['action', 'asCorrection', 'choices', 'client', 'group', 'isDeferred', 'isDone', 'item',
    'itemRevision', 'nonce', 'sentAt', 'target', 'text'];
  const sorted = {};
  for (const name of names) sorted[name] = material[name] === undefined ? null : material[name];
  return JSON.stringify(sorted);
}

export async function signed(target, item, fields) {
  await settleSigning();
  if (!session.signing) return fields;
  const nonce = base64Url(crypto.getRandomValues(new Uint8Array(18)));
  const body = { ...SIGNED_DEFAULTS, ...fields, nonce };
  const text = signedText(target, item, body);
  const signature = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, session.signing.pair.privateKey,
    new TextEncoder().encode(text));
  return { ...body, signature: { key: session.signing.fingerprint, value: base64Url(signature) } };
}

// Sending a held response on is signed too, over what will go out: a
// follow-up when its item is gone or the session refused it, against the
// item's revision now, as a correction. If that has changed by the time it
// arrives, the server says so, and the person looks again.
export async function signedResend(response) {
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
