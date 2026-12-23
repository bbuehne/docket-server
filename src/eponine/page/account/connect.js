// Letting a machine in, at /docket/connect: it shows a code, and the person
// types it here to say yes or no.

import { call, Refused } from '../shared/api.js';
import { $, asText } from '../shared/dom.js';

export function showConnect() {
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

function mayDo({ kind, scopes }) {
  if (kind === 'session') return 'It may publish a Claude Code session\'s questions and take your answers to them.';
  if (scopes.includes('lists:publish')) return 'It may publish lists of your projects\' issues, and nothing else. It can\'t see your docket.';
  if (scopes.includes('lists:read')) return 'It may read the lists of your projects\' issues, and nothing else. It can\'t see your docket.';
  if (scopes.includes('answer')) return 'It may see your docket and answer it, as you.';
  return 'It may see your docket, not answer it.';
}

export async function lookUpCode() {
  const code = $('user-code').value.trim();
  $('connect-request').hidden = true;
  $('connect-result').textContent = '';
  $('connect-error').textContent = '';
  if (!code) return;
  try {
    const request = await call('GET', `/v1/device/${encodeURIComponent(code)}`);
    $('connect-label').textContent = asText(request.label);
    $('connect-may').textContent = mayDo(request);
    $('connect-request').hidden = false;
  } catch (error) {
    $('connect-error').textContent = error instanceof Refused && error.status === 403
      ? 'This sign-in cannot let a machine in: it needs to be able to answer.'
      : asText(error.message);
  }
}

export async function decideCode(approve) {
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

export function forgetCode() {
  $('connect-request').hidden = true;
  $('user-code').value = '';
  $('connect-result').textContent = '';
}
