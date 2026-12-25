"""The message formats, written out for other programs.

The models in `models.py` are the one place the formats are written. This
module exports them as one JSON Schema file, and as TypeScript types made from
that schema, for clients written in other languages (CC-Docket first). The
files are committed under `schema/v1/`; a test fails when they differ from a
fresh export, so they can't drift from the server.

    uv run python -m eponine.schema          # write the files
    uv run python -m eponine.schema --check  # fail if they are stale
    uv run python -m eponine.schema --compare PATH  # is a copy of the types current?
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Literal

from fastapi.routing import APIRoute
from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from . import models
from .models import API, EVENTS, MAX_DEPTH

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schema' / f'v{API}'
SCHEMA_FILE = 'docket.schema.json'
TYPES_FILE = 'docket.d.ts'

#: What a caller sends, checked as it comes in.
INBOUND: tuple[type[BaseModel], ...] = (
    models.ConnectIn, models.QueueIn, models.OutcomeIn, models.RespondIn, models.ResolveIn, models.SettingsIn,
    models.SignInIn, models.DeviceStartIn, models.DeviceTokenIn, models.DeviceDecideIn, models.KeyNewIn,
    models.PushSubscribeIn, models.PushUnsubscribeIn, models.ApnsDeviceIn, models.ApnsDeviceRemoveIn,
    models.SigningKeyIn, models.MuteIn, models.DecisionsSeenIn, models.ShareIn, models.TeamMemberIn, models.TeamRemoveIn,
    models.TeamRetentionIn, models.StakeholderQuestionIn, models.StakeholderEditIn, models.StakeholderAnswerIn,
    models.StakeholderDecideIn, models.StakeholderPassOnIn, models.PassedOnSeenIn, models.LeftSeenIn, models.UploadIn,
    models.StakeholderSettingsIn, models.IssueListIn,
)
#: What the server sends back, and on the event stream.
OUTBOUND: tuple[type[BaseModel], ...] = (
    models.Health, models.Connected, models.QueueTaken, models.Responses, models.OutcomeTaken, models.Ended,
    models.Targets, models.Response, models.Settings, models.Problem, models.SignedIn, models.Me,
    models.DeviceStarted, models.DeviceToken, models.DeviceRequest, models.DeviceDecided, models.Keys,
    models.KeyIssued, models.KeyRevoked, models.PushKey, models.PushSubscribed, models.SigningKey, models.SignInMethods, models.Teams, models.Team, models.Shares,
    models.Devices, models.Muted, models.DecisionsSeen, models.StakeholderQuestion, models.StakeholderQuestions,
    models.PassedOnSeen, models.LeftSeen, models.UploadStarted, models.PassedFileOpened, models.StakeholderSettings, models.IssueListTaken, models.IssueListDeleted, models.IssueList, models.IssueLists,
    *EVENTS.values(),
)


def _defs() -> dict[str, Any]:
    pairs: list[tuple[type[BaseModel], Literal['validation', 'serialization']]] = [
        *((model, 'validation') for model in INBOUND), *((model, 'serialization') for model in OUTBOUND)]
    _, schema = models_json_schema(pairs, ref_template='#/$defs/{model}')
    return _closed_maps(schema['$defs'])


@functools.cache
def formats() -> str:
    """A fingerprint of every message's shape: it changes whenever a model
    does. The export carries it, and the server reports it at /v1/health, so
    a client holding a copy of the types can tell when its copy is behind."""
    return fingerprint(_defs())


def fingerprint(defs: dict[str, Any]) -> str:
    material = json.dumps(defs, sort_keys=True, ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(material).hexdigest()[:16]


def endpoints() -> list[dict[str, Any]]:
    """Each API call: its method and path, what it takes and what it gives,
    read from the app itself so the list can't fall behind it."""
    from .app import create_app

    app = create_app(':memory:')
    found = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.include_in_schema:
            continue
        body: Any = route.body_field.field_info.annotation if route.body_field else None
        given: Any = route.response_model
        for method in sorted(route.methods or ()):
            found.append({
                'method': method,
                'path': route.path,
                'request': None if body is None else f'#/$defs/{body.__name__}',
                # The one call with no model is the event stream: Server-Sent
                # Events, each named in x-events.
                'response': 'text/event-stream: see x-events' if given is None else f'#/$defs/{given.__name__}',
            })
    return sorted(found, key=lambda one: (one['path'], one['method']))


def _closed_maps(node: Any) -> Any:
    """Pydantic writes a dict whose keys have a pattern as `patternProperties`,
    which lets a key that fails the pattern through. Rewritten here as
    `propertyNames` and `additionalProperties`, so the schema refuses what the
    server refuses."""
    if isinstance(node, list):
        return [_closed_maps(one) for one in node]
    if not isinstance(node, dict):
        return node
    node = {key: _closed_maps(value) for key, value in node.items()}
    patterns = node.get('patternProperties')
    if isinstance(patterns, dict) and len(patterns) == 1 and 'properties' not in node:
        (pattern, value), = patterns.items()
        del node['patternProperties']
        node['propertyNames'] = {**node.get('propertyNames', {}), 'pattern': pattern}
        node['additionalProperties'] = value
    return node


def bundle() -> dict[str, Any]:
    return {
        '$schema': 'https://json-schema.org/draft/2020-12/schema',
        '$id': f'https://eponine/schema/v{API}/{SCHEMA_FILE}',
        'title': f'Eponine messages, api {API}',
        'description': (
            'Every message Eponine takes and sends. Made from the server\'s own models by '
            '`python -m eponine.schema`: edit the models, not this file. A few rules are not here, as '
            f'JSON Schema cannot say them: a tool\'s `content` and `meta` may nest at most {MAX_DEPTH} levels, the '
            'object itself being level 0 and any value inside it one level down; a number must be one JSON can '
            'carry; an id is listed once; and a date is a real one.'),
        'x-api': API,
        'x-formats': formats(),
        'x-endpoints': endpoints(),
        'x-events': {name: f'#/$defs/{model.__name__}' for name, model in EVENTS.items()},
        '$defs': _defs(),
    }


# -- TypeScript ----------------------------------------------------------------------


def _rules(node: dict[str, Any], prefix: str = '') -> list[str]:
    """A node's limits, as comment tags. A nullable field's limits are on its
    non-null branch; an array's entries' limits are tagged `each`."""
    found = []
    for key in ('minLength', 'maxLength', 'maxItems', 'pattern'):
        if key in node and not (key == 'minLength' and node[key] == 0):
            found.append(f'@{prefix}{key} {node[key]}')
    for branch in node.get('anyOf', []):
        if branch.get('type') == 'string':
            found += _rules(branch, prefix)
    if isinstance(node.get('items'), dict):
        found += _rules(node['items'], 'each.')
    return found


def _doc(node: dict[str, Any], indent: str) -> str:
    lines = []
    if node.get('description'):
        lines += node['description'].splitlines()
    lines += _rules(node)
    if not lines:
        return ''
    if len(lines) == 1:
        return f'{indent}/** {lines[0]} */\n'
    return f'{indent}/**\n' + ''.join(f'{indent} * {line}'.rstrip() + '\n' for line in lines) + f'{indent} */\n'


def _key(name: str) -> str:
    return name if re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_$]*', name) else json.dumps(name)


def _type(node: dict[str, Any], indent: str) -> str:
    if '$ref' in node:
        return node['$ref'].rsplit('/', 1)[1]
    if 'const' in node:
        return json.dumps(node['const'])
    if 'enum' in node:
        return ' | '.join(json.dumps(one) for one in node['enum'])
    if 'anyOf' in node:
        parts: list[str] = []
        for one in node['anyOf']:
            part = _type(one, indent)
            if part not in parts and not (part == 'number' and 'number' in parts):
                parts.append(part)
        return ' | '.join(parts)
    kind = node.get('type')
    if kind == 'string':
        return 'string'
    if kind in ('integer', 'number'):
        return 'number'
    if kind == 'boolean':
        return 'boolean'
    if kind == 'null':
        return 'null'
    if kind == 'array':
        inner = _type(node.get('items', {}), indent)
        return f'Array<{inner}>'
    if kind == 'object' or 'properties' in node:
        return _object(node, indent)
    return 'unknown'


def _object(node: dict[str, Any], indent: str) -> str:
    properties = node.get('properties', {})
    extra = node.get('additionalProperties', True)
    if not properties:
        value = 'unknown' if extra in (True, None) else _type(extra, indent)
        return f'{{ [key: string]: {value} }}'
    required = set(node.get('required', []))
    inner = indent + '  '
    lines = ['{']
    for name, value in properties.items():
        optional = '' if name in required else '?'
        lines.append(_doc(value, inner).rstrip('\n'))
        lines.append(f'{inner}{_key(name)}{optional}: {_type(value, inner)}')
    lines.append(f'{indent}}}')
    return '\n'.join(line for line in lines if line != '')


def typescript(schema: dict[str, Any]) -> str:
    out = [
        f'// Eponine messages, api {schema["x-api"]}.',
        '// Made from docket.schema.json by `python -m eponine.schema`: edit the server\'s models, not this.',
        '// Lengths and patterns are in the comments; the server checks them, and refuses a message that breaks one.',
        '',
        f'export declare const API: {schema["x-api"]}',
        '/** The fingerprint of these formats. The server reports its own at GET /v1/health: when the two differ,',
        ' *  this copy is behind (or ahead of) the server, and should be copied again. */',
        f'export declare const FORMATS: {json.dumps(schema["x-formats"])}',
        '',
    ]
    for name, node in schema['$defs'].items():
        if node.get('type') == 'object' and node.get('properties'):
            doc = _doc({'description': node.get('description')}, '')
            out.append(f'{doc}export interface {name} {_object(node, "")}\n')
        else:
            out.append(f'{_doc(node, "")}export type {name} = {_type(node, "")}\n')
    events = ', '.join(f'{_key(name)}: {ref.rsplit("/", 1)[1]}' for name, ref in schema['x-events'].items())
    out.append('/** Each event on the client stream, by name, and what its data holds. */')
    out.append(f'export interface Events {{ {events} }}\n')
    return '\n'.join(out)


# -- files -----------------------------------------------------------------------------


def rendered() -> dict[str, str]:
    schema = bundle()
    return {
        SCHEMA_FILE: json.dumps(schema, indent=2, ensure_ascii=False) + '\n',
        TYPES_FILE: typescript(schema),
    }


def stale(directory: Path = SCHEMA_DIR) -> list[str]:
    """The exported files that differ from a fresh export, or are missing."""
    return [name for name, text in rendered().items()
            if not (directory / name).is_file() or (directory / name).read_text(encoding='utf-8') != text]


def write(directory: Path = SCHEMA_DIR) -> list[str]:
    directory.mkdir(parents=True, exist_ok=True)
    changed = stale(directory)
    for name, text in rendered().items():
        if name in changed:
            (directory / name).write_text(text, encoding='utf-8', newline='\n')
    return changed


FORMATS_LINE = re.compile(r'export declare const FORMATS: "([0-9a-f]{16})"')


def compare(path: Path) -> str | None:
    """Why a copy of the types differs from this export, or None when it is
    current. Only the fingerprint is compared, so a copy may carry its own
    header."""
    if not path.is_file():
        return f'{path} does not exist'
    found = FORMATS_LINE.search(path.read_text(encoding='utf-8'))
    if found is None:
        return f'{path} has no FORMATS fingerprint: it was copied before fingerprints, or is not a copy of {TYPES_FILE}'
    if found.group(1) != formats():
        return (f'{path} is behind (or ahead of) this server: its formats are {found.group(1)}, the server\'s '
                f'{formats()}. Copy schema/v{API}/{TYPES_FILE} again.')
    return None


def main(argv: list[str]) -> int:
    if '--compare' in argv:
        at = argv.index('--compare')
        if at + 1 >= len(argv):
            print('--compare needs the path of a copy of the types', file=sys.stderr)
            return 2
        problem = compare(Path(argv[at + 1]))
        print(problem or f'current: formats {formats()}', file=sys.stderr if problem else sys.stdout)
        return 1 if problem else 0
    if '--check' in argv:
        changed = stale()
        for name in changed:
            print(f'stale: schema/v{API}/{name}. Run: uv run python -m eponine.schema')
        return 1 if changed else 0
    for name in write():
        print(f'wrote schema/v{API}/{name}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
