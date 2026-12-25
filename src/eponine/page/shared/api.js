// Talking to the server, and as whom. Everything goes to this server's own
// /v1 calls, the same ones any other client uses.

export const KEY_STORE = 'docket.key';

export const session = {
  key: null,            // a pasted key, sent in a header; null when signed in by password
  signedIn: false,      // signed in by password: the key is in a cookie this script never sees
  me: null,             // the signed-in person's name
  signing: null,        // { pair, fingerprint } once this device's signing key is registered
  signingReady: null,   // the registration under way, for what must wait for it
  ended: 0,             // how many sign-ins have ended on this page
};

export class Refused extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
  }
}

export const connected = () => session.key !== null || session.signedIn;

// What happens when the server no longer takes this sign-in: set by signin.js.
let refused = () => {};
export function onRefused(what) {
  refused = what;
}
export function signedOutByServer() {
  refused(session.key ? 'The server no longer accepts this key. Paste another.' : 'Signed out. Sign in again.');
}

// A pasted key goes in a header and the cookie stays out; signed in by
// password, the browser sends its cookie, to this server only.
export function credentialsOf() {
  return session.key
    ? { headers: { Authorization: `Bearer ${session.key}` }, credentials: 'omit' }
    : { headers: {}, credentials: 'same-origin' };
}

// A browser says only "Failed to fetch" when there is no server to answer.
async function reach(path, how) {
  try {
    return await fetch(path, how);
  } catch {
    throw new Error("The server can't be reached just now. Try again once this page says Live.");
  }
}

// What the server said was wrong with a message, by the name of the part.
function whatIsWrong(detail) {
  const [first] = Array.isArray(detail) ? detail : [];
  if (!first || typeof first.msg !== 'string') return null;
  const part = Array.isArray(first.loc) ? first.loc.filter(one => one !== 'body').join(' ') : '';
  return `The server could not take that: ${part ? `${part}: ` : ''}${first.msg}.`;
}

// What was asked under a sign-in that has since ended is no longer anyone's
// here: its answer isn't shown, and its refusal signs nobody out.
function stillSignedIn(ended) {
  if (session.ended !== ended || !connected()) throw new Error('Signed out before the server answered.');
}

// `isLeaving`: the page is closing, and the browser is to finish it alone.
export async function call(method, path, body, quiet, isLeaving = false) {
  const { ended } = session;
  stillSignedIn(ended);
  const how = credentialsOf();
  const answer = await reach(path, {
    method,
    headers: {
      ...how.headers,
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
    credentials: how.credentials,
    referrerPolicy: 'no-referrer',
    keepalive: isLeaving,
  });
  stillSignedIn(ended);
  if (answer.status === 401 && !quiet) {
    signedOutByServer();
    throw new Refused(401, 'unknown, revoked or expired key');
  }
  let data = null;
  try {
    data = await answer.json();
  } catch {
    data = null;
  }
  stillSignedIn(ended);
  if (!answer.ok) {
    const detail = data && data.detail;
    throw new Refused(answer.status, typeof detail === 'string' ? detail : whatIsWrong(detail) ?? `The server answered ${answer.status}.`);
  }
  return data;
}
