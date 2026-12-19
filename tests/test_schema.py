"""The exported message formats: that they match the server, and that other
programs checking against them would reach the server's verdict."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from pydantic import ValidationError

from docket_server import models, schema
from test_server import World, connect, poll, question, respond, send_queue, world  # noqa: F401

EXAMPLES = schema.SCHEMA_DIR / 'examples'


def exported() -> dict[str, Any]:
    return json.loads((schema.SCHEMA_DIR / schema.SCHEMA_FILE).read_text(encoding='utf-8'))


def checker(name: str) -> jsonschema.Draft202012Validator:
    """A validator for one message, as a program outside the server would make it."""
    bundle = exported()
    return jsonschema.Draft202012Validator({**bundle, '$ref': f'#/$defs/{name}'})


def test_the_committed_files_match_a_fresh_export() -> None:
    assert schema.stale() == [], 'Run: uv run python -m docket_server.schema'


def test_every_call_names_messages_the_schema_describes() -> None:
    bundle = exported()
    for call in bundle['x-endpoints']:
        for ref in (call['request'], call['response']):
            if ref is not None and ref.startswith('#/$defs/'):
                assert ref.removeprefix('#/$defs/') in bundle['$defs'], (call['path'], ref)


def test_the_fingerprint_follows_the_formats_and_a_copy_can_be_compared(tmp_path) -> None:
    bundle = exported()
    types = (schema.SCHEMA_DIR / schema.TYPES_FILE).read_text(encoding='utf-8')
    assert bundle['x-formats'] == schema.formats() and f'FORMATS: "{schema.formats()}"' in types

    copy = tmp_path / 'docket-server.d.ts'
    copy.write_text('// Copied from docket-server; refresh with ...\n' + types, encoding='utf-8')
    assert schema.compare(copy) is None, 'a copy may carry its own header'

    copy.write_text(types.replace(schema.formats(), '0' * 16), encoding='utf-8')
    assert 'is behind' in (schema.compare(copy) or '')
    copy.write_text('export interface Old {}\n', encoding='utf-8')
    assert 'no FORMATS fingerprint' in (schema.compare(copy) or '')
    assert 'does not exist' in (schema.compare(tmp_path / 'missing.d.ts') or '')

    # Any change to a message's shape, however small, changes the fingerprint.
    defs = exported()['$defs']
    assert schema.fingerprint(defs) == schema.formats()
    changed = json.loads(json.dumps(defs))
    changed['Health']['properties']['version']['maxLength'] = 20
    assert schema.fingerprint(changed) != schema.formats()


def test_the_exported_schema_is_itself_valid() -> None:
    jsonschema.Draft202012Validator.check_schema(exported())


def example_cases() -> list[Any]:
    cases = []
    for path in sorted(EXAMPLES.glob('*.json')):
        given = json.loads(path.read_text(encoding='utf-8'))
        for verdict in ('valid', 'invalid'):
            for case in given[verdict]:
                cases.append(pytest.param(path.stem, verdict == 'valid', case, id=f'{path.stem}: {case["why"]}'))
    return cases


@pytest.mark.parametrize(('name', 'is_valid', 'case'), example_cases())
def test_each_example_gets_the_same_verdict_from_the_server_and_the_schema(
        name: str, is_valid: bool, case: dict[str, Any]) -> None:
    model = getattr(models, name)
    try:
        model.model_validate(case['message'])
        server_accepts = True
    except ValidationError:
        server_accepts = False
    schema_accepts = checker(name).is_valid(case['message'])

    assert server_accepts == is_valid
    if 'serverOnly' in case:
        # A rule JSON Schema can't say: the schema lets it through.
        assert schema_accepts and not is_valid
    else:
        assert schema_accepts == is_valid


def test_every_example_file_names_a_message_in_the_schema() -> None:
    names = set(exported()['$defs'])
    for path in EXAMPLES.glob('*.json'):
        assert path.stem in names, path.name


def test_what_the_server_really_sends_fits_the_exported_schema(world: World) -> None:  # noqa: F811
    """A whole exchange, with every reply and every event checked against the
    exported file rather than the models, so a gap in the export shows."""
    hub = world.http.app.state.hub  # type: ignore[attr-defined]
    stream = hub.subscribe(1)

    def fits(name: str, value: Any) -> None:
        errors = [error.message for error in checker(name).iter_errors(value)]
        assert errors == [], f'{name}: {errors}'

    fits('Health', world.http.get('/v1/health').json())
    target = connect(world)
    send_queue(world, target, question(), question('q2', 'Which port?', status='assumed', assumption='8780'))
    fits('Targets', world.http.get('/v1/targets', headers=world.as_('phone')).json())
    fits('Response', respond(world, target).json())
    held = respond(world, target, item='q2', revision=1)
    fits('Response', held.json())
    fits('Responses', world.http.get('/v1/review', headers=world.as_('phone')).json())
    taken = poll(world, target)
    fits('Responses', {'responses': taken})
    outcome = world.http.post(f'/v1/targets/{target}/responses/{taken[0]["id"]}/outcome',
                              headers=world.as_('session'), json={'accepted': True, 'outcome': 'answered'})
    fits('OutcomeTaken', outcome.json())
    resolved = world.http.post(f'/v1/responses/{held.json()["id"]}/resolve', headers=world.as_('phone'),
                               json={'decision': 'send'})
    fits('Response', resolved.json())
    fits('Settings', world.http.put('/v1/settings', headers=world.as_('phone'), json={'movedOn': 'correction'}).json())
    fits('Ended', world.http.post(f'/v1/targets/{target}/end', headers=world.as_('session')).json())
    fits('Problem', world.http.post(f'/v1/targets/{target}/end', headers=world.as_('phone')).json())
    fits('Problem', respond(world, target, text='bell\x07').json())

    events = exported()['x-events']
    seen = set()
    while not stream.empty():
        event, data = stream.get_nowait().removesuffix('\n\n').split('\n')
        name = event.removeprefix('event: ')
        fits(events[name].rsplit('/', 1)[1], json.loads(data.removeprefix('data: ')))
        seen.add(name)
    assert seen == {'target', 'queue', 'response'}


def test_the_types_file_names_every_message() -> None:
    types = (schema.SCHEMA_DIR / schema.TYPES_FILE).read_text(encoding='utf-8')
    for name in exported()['$defs']:
        assert f'export interface {name} ' in types or f'export type {name} = ' in types, name


def test_the_examples_folder_is_where_the_schema_is() -> None:
    assert EXAMPLES.is_dir() and Path(schema.SCHEMA_DIR, schema.SCHEMA_FILE).is_file()
