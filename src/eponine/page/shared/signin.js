// Signing in and out, the same on every page: by password, through an identity
// provider or Cloudflare Access, or with a pasted key. The page says what it
// is called, what it reads first, and what it does once that is there.

import { KEY_STORE, Refused, call, connected, onRefused, session } from './api.js';
import { $, asText } from './dom.js';
import { applyTheme, currentTheme, nextTheme, showLink } from './header.js';
import { endPush } from './push.js';
import { readySigning } from './signing.js';

let page = {
  title: '',                 // what this page is called, in the browser's tab
  load: async () => {},      // reads what the page shows; fails if this sign-in can't
  opened: () => {},          // shows it, signed in
  closed: () => {},          // clears everything of the person's from it
  knowsWho: () => {},        // the person's name is known now
  left: async () => {},            // they signed out themselves: nothing unsent is kept either
  cannotLoad: 'This key cannot be used here.',
  signInFirst: '',           // said with the sign-in form when nobody is signed in
};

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

export function signOut(why) {
  session.ended += 1;
  session.key = null;
  session.signedIn = false;
  session.me = null;
  session.signing = null;
  session.signingReady = null;
  try {
    localStorage.removeItem(KEY_STORE);
  } catch {
    // Storage may be off; nothing was kept then.
  }
  // Nothing of the person's stays, on screen or behind it: the next to use
  // this browser may be someone else.
  page.closed();
  $('forget').hidden = true;
  $('nav').hidden = true;
  $('who').textContent = '';
  document.title = page.title;
  $('signin').hidden = false;
  offerSignInMethods();
  const failure = new URLSearchParams(location.search).get('signin');
  $('signin-error').textContent = why || SIGN_IN_FAILURES[failure] || '';
  showLink('', 'Not connected');
}

async function signIn(key) {
  session.key = key;
  session.signedIn = false;
  $('signin-error').textContent = '';
  try {
    await page.load();
  } catch (error) {
    if (error instanceof Refused && error.status === 403) signOut(page.cannotLoad);
    else if (session.key) signOut(`Could not reach the server: ${error.message}`);
    return;
  }
  try {
    localStorage.setItem(KEY_STORE, key);
  } catch {
    // Kept for this visit only.
  }
  $('forget').textContent = 'Forget key';
  opened();
}

// Signed in by password, or by a cookie still good from an earlier visit.
async function withCookie() {
  session.key = null;
  session.signedIn = true;
  try {
    await page.load();
  } catch (error) {
    if (session.signedIn) signOut(`Could not reach the server: ${error.message}`);
    return;
  }
  $('forget').textContent = 'Sign out';
  opened();
}

// Who is signed in, and on which server: a person may have more than one.
async function showWho() {
  try {
    const me = await call('GET', '/v1/me', undefined, true);
    if (!connected()) return;  // Signed out while it was on its way.
    session.me = asText(me.person);
    page.knowsWho();
    $('who').textContent = `${session.me} · ${location.host}`;
    document.title = `${page.title} · ${session.me} · ${location.host}`;
  } catch {
    $('who').textContent = location.host;
  }
}

function opened() {
  if (!connected()) return;
  session.signingReady = readySigning();
  showWho();
  $('signin').hidden = true;
  $('forget').hidden = false;
  $('nav').hidden = false;
  page.opened();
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

// Behind Cloudflare Access, Cloudflare has already signed the person in: the
// server checks its token and signs this browser in without a password. Where
// the server doesn't use Access, or Access signed in nobody it knows, the
// password form is shown, with the reason if there is one worth telling.
async function signInWithAccess() {
  let answer;
  try {
    answer = await fetch('/v1/signin/access', {
      method: 'POST',
      cache: 'no-store',
      credentials: 'same-origin',
      referrerPolicy: 'no-referrer',
    });
  } catch {
    signOut(page.signInFirst);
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
  signOut(typeof detail === 'string' && detail ? `${detail}.` : page.signInFirst);
}

async function leave() {
  await page.left();
  // This browser's notifications go with them: the next to use it may be
  // someone else. A push service that is slow to answer isn't waited for.
  await Promise.race([endPush(), new Promise(resolve => setTimeout(resolve, 3000))]);
  if (session.signedIn) {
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

// Starts a page: its header and sign-in form, then whoever is signed in.
export function startPage(given) {
  page = { ...page, ...given };
  onRefused(signOut);
  applyTheme(currentTheme());
  $('theme').addEventListener('click', () => nextTheme());
  $('forget').addEventListener('click', () => leave());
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
  session.signedIn = true;
  call('GET', '/v1/me', undefined, true)
    .then(() => withCookie())
    .catch(() => signInWithAccess());
}
