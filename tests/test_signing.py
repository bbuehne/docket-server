"""Signed responses: a device signs, the server checks and relays, the session
can check again; the server can't make a signature of its own."""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

import eponine
from eponine.schema import SCHEMA_DIR
from eponine.signing import asked_digest, asked_text, fingerprint_of, signed_text, verifies
from test_server import World, connect, poll, question, send_queue, world  # noqa: F401


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


class SigningDevice:
    """What the docket page does with WebCrypto: a P-256 key pair, the public
    half exported raw, signatures as r and s."""

    def __init__(self) -> None:
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.public = b64(self.private.public_key().public_bytes(serialization.Encoding.X962,
                                                                 serialization.PublicFormat.UncompressedPoint))

    def sign(self, text: str) -> str:
        r, s = decode_dss_signature(self.private.sign(text.encode('utf-8'), ec.ECDSA(hashes.SHA256())))
        return b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))

    def response(self, target: str, item: str = 'q1', **fields) -> dict:
        body = {'action': 'answer', 'itemRevision': 1, 'client': 'phone', 'choices': ['Spaces'], 'text': '',
                'isDone': None, 'isDeferred': None, 'group': None, 'asCorrection': False, 'sentAt': 1800000000.5,
                'nonce': secrets.token_urlsafe(18), **fields}
        body['signature'] = {'key': fingerprint_of(self.public), 'value': self.sign(signed_text(target, item, body))}
        return body


def register(world: World, device: SigningDevice, who: str = 'phone'):  # noqa: F811
    return world.http.put('/v1/signing-key', headers=world.as_(who), json={'publicKey': device.public})


def test_a_signed_answer_reaches_the_session_with_what_it_needs_to_check_it(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    assert world.http.get('/v1/signing-key', headers=world.as_('phone')).json() == {'fingerprint': None}
    registered = register(world, device).json()['fingerprint']
    assert registered == fingerprint_of(device.public) and len(registered) == 24
    target = connect(world)
    send_queue(world, target, question())
    sent = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('phone'),
                           json=device.response(target))
    assert sent.status_code == 200, sent.text

    given = poll(world, target)[0]
    assert given['signature']['key'] == registered
    assert given['signerKey'] == device.public and fingerprint_of(given['signerKey']) == registered
    # The session checks it with the key its person approved, not one the server names.
    assert verifies(device.public, given['signed'], given['signature']['value'])
    said = json.loads(given['signed'])
    assert said['target'] == target and said['item'] == 'q1' and said['choices'] == ['Spaces']
    assert said['nonce'] and said['itemRevision'] == 1


def test_a_server_cannot_change_a_signed_answer_unnoticed(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    register(world, device)
    target = connect(world)
    send_queue(world, target, question())
    world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('phone'),
                    json=device.response(target))
    given = poll(world, target)[0]
    forged = given['signed'].replace('"Spaces"', '"Tabs"')
    assert not verifies(device.public, forged, given['signature']['value'])
    impostor = SigningDevice()
    assert not verifies(device.public, given['signed'], impostor.sign(given['signed']))


def test_a_bad_signature_is_refused_at_once(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    register(world, device)
    target = connect(world)
    send_queue(world, target, question())
    url = f'/v1/targets/{target}/items/q1/responses'

    tampered = device.response(target)
    tampered['choices'] = ['Tabs']
    assert world.http.post(url, headers=world.as_('phone'), json=tampered).status_code == 400

    other = SigningDevice().response(target)
    assert world.http.post(url, headers=world.as_('phone'), json=other).status_code == 400, 'not its key'

    no_nonce = device.response(target)
    no_nonce['nonce'] = None
    assert world.http.post(url, headers=world.as_('phone'), json=no_nonce).status_code == 400

    desktop = device.response(target, client='Desktop app')
    assert world.http.post(url, headers=world.as_('desktop'), json=desktop).status_code == 400, 'registered by phone only'

    unsigned = {'action': 'answer', 'itemRevision': 1, 'client': 'phone', 'choices': ['Spaces']}
    assert world.http.post(url, headers=world.as_('phone'), json=unsigned).status_code == 200, 'signing is optional'
    assert poll(world, target)[0]['signature'] is None


def test_only_a_device_that_answers_registers_a_signing_key(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    assert register(world, device, 'dashboard').status_code == 403
    assert register(world, device, 'session').status_code == 403
    bad = world.http.put('/v1/signing-key', headers=world.as_('phone'), json={'publicKey': 'A' * 86})
    assert bad.status_code == 400


def test_a_fingerprint_is_short_and_stable() -> None:
    device = SigningDevice()
    assert fingerprint_of(device.public) == fingerprint_of(device.public)
    assert fingerprint_of(device.public) != fingerprint_of(SigningDevice().public)
    assert len(fingerprint_of(device.public).split('-')) == 5


def test_the_signed_text_is_what_a_browser_would_make() -> None:
    # JSON.stringify of the same object, keys sorted: whole times have no ".0",
    # and text that isn't ASCII stays as it is.
    text = signed_text('t1', 'q1', {'action': 'answer', 'itemRevision': 2, 'client': 'docket page',
                                    'choices': ['Café'], 'text': 'line one\nline two', 'isDone': None,
                                    'isDeferred': None, 'group': None, 'asCorrection': False,
                                    'sentAt': 1800000000.0, 'nonce': 'n' * 16})
    assert text == ('{"action":"answer","asCorrection":false,"choices":["Café"],"client":"docket page",'
                    '"group":null,"isDeferred":null,"isDone":null,"item":"q1","itemRevision":2,'
                    '"nonce":"nnnnnnnnnnnnnnnn","sentAt":1800000000,"target":"t1",'
                    '"text":"line one\\nline two"}')
    assert '"sentAt":1800000000.5' in signed_text('t', 'q', {'sentAt': 1800000000.5})


def held_signed_answer(world: World, device: SigningDevice) -> tuple[str, str]:  # noqa: F811
    """A signed answer to q1 as first read, held because q1 changed since."""
    register(world, device)
    target = connect(world)
    send_queue(world, target, question())
    send_queue(world, target, question(title='Tabs or spaces, reworded?'))
    held = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('phone'),
                           json=device.response(target)).json()
    assert held['state'] == 'review' and held['conflict'] == 'changed'
    return target, held['id']


def resend_body(device: SigningDevice, target: str, item: str = 'q1', **fields) -> dict:
    body = {'action': 'answer', 'itemRevision': 2, 'client': 'phone', 'choices': ['Spaces'], 'text': '',
            'isDone': None, 'isDeferred': None, 'group': None, 'asCorrection': True, 'sentAt': 1800000100.25,
            'nonce': secrets.token_urlsafe(18), **fields}
    return {'decision': 'send', 'sentAt': body['sentAt'], 'nonce': body['nonce'],
            'signature': {'key': fingerprint_of(device.public), 'value': device.sign(signed_text(target, item, body))}}


def test_sending_a_held_answer_on_is_signed_over_what_goes_out(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    target, held = held_signed_answer(world, device)
    sent = world.http.post(f'/v1/responses/{held}/resolve', headers=world.as_('phone'), json=resend_body(device, target))
    assert sent.status_code == 200, sent.text
    given = poll(world, target)[0]
    said = json.loads(given['signed'])
    assert said['itemRevision'] == 2 and said['asCorrection'] is True and said['action'] == 'answer'
    assert given['itemRevision'] == 2 and given['asCorrection'] is True
    assert verifies(device.public, given['signed'], given['signature']['value'])


def test_a_resend_signed_over_the_old_item_is_refused(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    target, held = held_signed_answer(world, device)
    stale = resend_body(device, target, itemRevision=1)
    assert world.http.post(f'/v1/responses/{held}/resolve', headers=world.as_('phone'), json=stale).status_code == 409
    assert world.http.get('/v1/review', headers=world.as_('phone')).json()['responses'][0]['id'] == held, 'still held'


def test_a_follow_up_to_a_gone_item_is_signed_as_one(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    target, held = held_signed_answer(world, device)
    send_queue(world, target)  # q1 is gone
    body = resend_body(device, target, action='followup', itemRevision=1)  # the item is gone: its last revision as read
    assert world.http.post(f'/v1/responses/{held}/resolve', headers=world.as_('phone'), json=body).status_code == 200
    given = poll(world, target)[0]
    assert given['action'] == 'followup' and json.loads(given['signed'])['action'] == 'followup'


def test_an_unsigned_resend_drops_the_old_signature(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    target, held = held_signed_answer(world, device)
    assert world.http.post(f'/v1/responses/{held}/resolve', headers=world.as_('phone'),
                           json={'decision': 'send'}).status_code == 200
    given = poll(world, target)[0]
    assert given['signed'] is None and given['signature'] is None and given['signerKey'] is None


# -- the question's own words --------------------------------------------------------

VECTORS = json.loads((SCHEMA_DIR / 'signing-vectors.json').read_text(encoding='utf-8'))


@pytest.mark.parametrize('case', VECTORS['asked'], ids=lambda case: case['why'])
def test_a_question_has_one_canonical_form(case: dict) -> None:
    assert asked_text(case['item']).decode('utf-8') == case['canonical']
    assert asked_digest(case['item']) == case['asked']


@pytest.mark.parametrize('case', VECTORS['signed'], ids=lambda case: case['why'])
def test_the_worked_signatures_hold(case: dict) -> None:
    assert signed_text(case['target'], case['item'], case['fields']) == case['text']
    assert ('"asked"' in case['text']) == ('asked' in case['fields'])
    assert ('"origin"' in case['text']) == ('origin' in case['fields'])
    assert fingerprint_of(case['publicKey']) == case['fingerprint']
    assert verifies(case['publicKey'], case['text'], case['signature'])


def test_the_page_makes_the_same_digests_as_the_server() -> None:
    node = shutil.which('node')
    if node is None:
        if os.environ.get('CI'):
            pytest.fail('the checks need Node to compare the page with the server')
        pytest.skip('needs Node')
    module = Path(eponine.__file__).parent / 'page' / 'shared' / 'canonical.js'
    script = (f'import {{ askedDigest }} from {json.dumps(module.as_uri())};\n'
              "import { readFileSync } from 'node:fs';\n"
              "const cases = JSON.parse(readFileSync(0, 'utf8')).asked;\n"
              'const made = [];\n'
              'for (const { item } of cases) made.push(await askedDigest(item));\n'
              'console.log(JSON.stringify(made));')
    ran = subprocess.run([node, '--input-type=module', '-e', script], input=json.dumps(VECTORS).encode('utf-8'),
                         capture_output=True, timeout=60)
    assert ran.returncode == 0, ran.stderr.decode('utf-8', 'replace')
    assert json.loads(ran.stdout) == [case['asked'] for case in VECTORS['asked']]


def test_a_signature_can_cover_the_question_as_it_was_shown(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    register(world, device)
    target = connect(world)
    send_queue(world, target, question())
    url = f'/v1/targets/{target}/items/q1/responses'

    other_words = device.response(target, asked=asked_digest(question(title='Delete everything?')))
    refused = world.http.post(url, headers=world.as_('phone'), json=other_words)
    assert refused.status_code == 409 and 'other words' in refused.json()['detail']
    assert poll(world, target) == []

    unsaid = device.response(target)
    unsaid['asked'] = asked_digest(question())
    assert world.http.post(url, headers=world.as_('phone'), json=unsaid).status_code == 400, 'not what was signed'

    sent = world.http.post(url, headers=world.as_('phone'), json=device.response(target, asked=asked_digest(question())))
    assert sent.status_code == 200, sent.text
    given = poll(world, target)[0]
    # The session compares this with the question it holds itself.
    assert json.loads(given['signed'])['asked'] == asked_digest(question())
    assert verifies(device.public, given['signed'], given['signature']['value'])
    assert 'asked' not in given['body']


def test_an_answer_to_words_since_changed_is_held_not_refused(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    register(world, device)
    target = connect(world)
    send_queue(world, target, question())
    reworded = question(title='Tabs or spaces, reworded?')
    send_queue(world, target, reworded)
    held = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('phone'),
                           json=device.response(target, asked=asked_digest(question()))).json()
    assert held['conflict'] == 'changed'

    # Sent on, it is signed over the words as they are now.
    def resend(shown: dict):
        asked = asked_digest(shown)
        return world.http.post(f'/v1/responses/{held["id"]}/resolve', headers=world.as_('phone'),
                               json={**resend_body(device, target, asked=asked), 'asked': asked})

    assert resend(question()).status_code == 409, 'the old words'
    assert resend(reworded).status_code == 200
    assert json.loads(poll(world, target)[0]['signed'])['asked'] == asked_digest(reworded)


@pytest.mark.parametrize('number', ['NaN', 'Infinity', '1' + '0' * 400, '1e999'])
def test_a_number_json_cannot_carry_is_refused_when_it_is_sent(world: World, number: str) -> None:  # noqa: F811
    target = connect(world)
    body = json.dumps({'items': [question()]}).replace('["Tabs", "Spaces"]', number)
    sent = world.http.put(f'/v1/targets/{target}/items', content=body,
                          headers={**world.as_('session'), 'Content-Type': 'application/json'})
    assert 400 <= sent.status_code < 500, sent.text
    assert 'input' not in sent.text, 'what was sent is not repeated'

    send_queue(world, target, question())
    answer = '{"action": "answer", "itemRevision": 1, "client": "phone", "choices": ["Tabs"], "sentAt": %s}' % number
    said = world.http.post(f'/v1/targets/{target}/items/q1/responses', content=answer,
                           headers={**world.as_('phone'), 'Content-Type': 'application/json'})
    assert 400 <= said.status_code < 500, said.text
    assert world.http.get('/v1/targets', headers=world.as_('phone')).status_code == 200


def test_a_number_too_long_for_javascript_is_covered_as_it_is_shown() -> None:
    big = {'kind': 'question', 'title': 'Which id?', 'content': {'id': 2**53 + 1}}
    assert b'9007199254740992' in asked_text(big)
