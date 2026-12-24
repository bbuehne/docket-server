// Eponine's own pages: a person's keys and teams (/docket/keys), and letting a
// machine in (/docket/connect). Any service's clients need these; none of it
// is about what those services ask.

import { call } from '../shared/api.js';
import { $ } from '../shared/dom.js';
import { showLink } from '../shared/header.js';
import { startPage } from '../shared/signin.js';
import { codeChanged, decideCode, forgetCode, lookUpCode, showConnect } from './connect.js';
import { copyNewKey, forgetKeys, hideNewKey, issueKey, showKeys } from './keys.js';

const connecting = location.pathname.replace(/\/+$/, '') === '/docket/connect';

const onSubmit = (form, what) => $(form).addEventListener('submit', event => {
  event.preventDefault();
  what();
});
onSubmit('connect-form', lookUpCode);
onSubmit('key-form', issueKey);
$('user-code').addEventListener('input', () => codeChanged());
$('connect-approve').addEventListener('click', () => decideCode(true));
$('connect-refuse').addEventListener('click', () => decideCode(false));
$('key-copy').addEventListener('click', () => copyNewKey());
$('key-done').addEventListener('click', () => hideNewKey());

startPage({
  title: 'Eponine',
  load: () => call('GET', '/v1/me'),
  opened: () => {
    showLink('live', 'Signed in');
    if (connecting) showConnect();
    else showKeys();
  },
  closed: () => {
    $('connect').hidden = true;
    $('keys').hidden = true;
    forgetKeys();
    forgetCode();
  },
  signInFirst: connecting ? 'Sign in first, then type the code.' : '',
});
