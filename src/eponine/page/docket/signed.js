// Answers signed by this device, so a session can tell they are its person's.

import { session } from '../shared/api.js';
import { askedDigest } from '../shared/canonical.js';
import { base64Url, settleSigning } from '../shared/signing.js';
import { state } from './state.js';

const SIGNED_DEFAULTS = {
  choices: [], text: '', isDone: null, isDeferred: null, group: null, asCorrection: false, sentAt: null, nonce: null,
};

function signedText(target, item, fields) {
  const material = { ...SIGNED_DEFAULTS, ...fields, target, item };
  const names = ['action', 'asCorrection', 'choices', 'client', 'group', 'isDeferred', 'isDone', 'item',
    'itemRevision', 'nonce', 'sentAt', 'target', 'text'];
  // Named only when there is one, so a signature without it reads as it always has.
  if (material.asked) names.splice(names.indexOf('asCorrection') + 1, 0, 'asked');
  if (material.origin) names.splice(names.indexOf('sentAt'), 0, 'origin');
  const sorted = {};
  for (const name of names) sorted[name] = material[name] === undefined ? null : material[name];
  return JSON.stringify(sorted);
}

// `shown` is the item as this page drew it: the signature then covers its
// words too, so the session can tell whether it is the question it asked.
export async function signed(target, item, fields, shown) {
  // Taken before anything is waited for, while it is still what was on screen.
  const words = shown ? { kind: shown.kind, title: shown.title, content: shown.content } : null;
  await settleSigning();
  if (!session.signing) return fields;
  const nonce = base64Url(crypto.getRandomValues(new Uint8Array(18)));
  const body = { ...SIGNED_DEFAULTS, ...fields, nonce };
  if (words) body.asked = await askedDigest(words);
  // The session's own id, so this is no answer to any other.
  const { origin } = state.targets.get(target) || {};
  if (origin) body.origin = origin;
  const text = signedText(target, item, body);
  const signature = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, session.signing.pair.privateKey,
    new TextEncoder().encode(text));
  return { ...body, signature: { key: session.signing.fingerprint, value: base64Url(signature) } };
}

// What a response is to: a decision, for a change, else an item.
export const answeredBy = (target, response) => ((target && target[response.action === 'change' ? 'decided' : 'items']) || [])
  .find(one => one.id === response.item);
export const isExtra = response => response.action === 'change' || response.action === 'decline';

// Sending a held response on is signed too, over what will go out: a
// follow-up when its item is gone or the session refused it, against the
// item's revision now, as a correction. A change stays one, against the
// decision as it is now, for as long as the session keeps that. If that has changed by the time it
// arrives, the server says so, and the person looks again.
export async function signedResend(response) {
  await settleSigning();
  const target = state.targets.get(response.target);
  const item = answeredBy(target, response);
  const body = response.body || {};
  const fields = {
    action: !item || (response.conflict === 'rejected' && !isExtra(response)) ? 'followup' : response.action,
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
  const made = await signed(response.target, response.item, fields, item);
  if (!made.signature) return { decision: 'send' };
  return {
    decision: 'send', sentAt: made.sentAt, nonce: made.nonce, signature: made.signature,
    ...(made.asked ? { asked: made.asked } : {}), ...(made.origin ? { origin: made.origin } : {}),
  };
}
