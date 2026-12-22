import { call, session } from './api.js';

export function base64Url(bytes) {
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
export async function readySigning() {
  session.signing = null;
  if (!window.crypto || !crypto.subtle || !window.indexedDB) return;
  try {
    const pair = await keyPair();
    const raw = await crypto.subtle.exportKey('raw', pair.publicKey);
    const { fingerprint } = await call('PUT', '/v1/signing-key', { publicKey: base64Url(raw) }, true);
    session.signing = { pair, fingerprint };
  } catch {
    session.signing = null;
  }
}

// An answer given the moment the page opens waits for this device's key to be
// registered, or it would go unsigned and the session couldn't tell whose it
// is. Not for ever: a server that doesn't say goes on without.
export async function settleSigning() {
  let timer;
  await Promise.race([session.signingReady, new Promise(resolve => { timer = setTimeout(resolve, 8000); })]);
  clearTimeout(timer);
}
