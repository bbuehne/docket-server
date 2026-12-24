"""Havresac: keeps files that tools and people share, for as long as they are
needed, and deletes them after. A companion to Eponine, which knows the people.

    havresac serve [--host 127.0.0.1] [--port 7391] [--behind-proxy]
    havresac check         (reads the settings file and says what is in force)

Its settings are in a TOML file, HAVRESAC_CONFIG or --config (default
~/.eponine/havresac.toml), and its files in the folder HAVRESAC_DATA or --data
(default ~/.eponine/havresac). See docs/havresac.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .config import BadSettings, load

DEFAULT_PORT = 7391


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='havresac', description='Keeps files that tools and people share.')
    parser.add_argument('--config', type=Path, default=_from('HAVRESAC_CONFIG', 'havresac.toml'))
    parser.add_argument('--data', type=Path, default=_from('HAVRESAC_DATA', 'havresac'))
    commands = parser.add_subparsers(dest='command', required=True)
    serve = commands.add_parser('serve', help='run the service')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=None, help=f'default {DEFAULT_PORT}, or HAVRESAC_PORT')
    serve.add_argument('--behind-proxy', action='store_true',
                       help='only a proxy or tunnel that encrypts can reach this address')
    serve.add_argument('--cloudflare', action='store_true', help='requests come through Cloudflare')
    commands.add_parser('check', help='read the settings file and say what is in force')
    args = parser.parse_args(argv)

    try:
        settings = load(args.config)
    except BadSettings as error:
        print(f'The settings file {args.config} can\'t be used: {error}.', file=sys.stderr)
        return 1
    if args.command == 'check':
        print(json.dumps(settings.model_dump(), indent=2))
        return 0

    from .. import is_free, is_loopback

    behind_proxy = args.behind_proxy or _is_on('HAVRESAC_BEHIND_PROXY')
    if not is_loopback(args.host) and not behind_proxy:
        print(f'Refusing to serve plain HTTP on {args.host}. Listen on 127.0.0.1 behind a tunnel or proxy, or, when only '
              'a proxy or tunnel can reach this address (as in a container), say so with --behind-proxy.', file=sys.stderr)
        return 1
    try:
        port = args.port if args.port is not None else int(os.environ.get('HAVRESAC_PORT') or DEFAULT_PORT)
    except ValueError:
        print(f"HAVRESAC_PORT is {os.environ['HAVRESAC_PORT']!r}, not a port number.", file=sys.stderr)
        return 1
    if not is_free(args.host, port):
        print(f'Port {port} on {args.host} is already in use by another program. Choose another with --port.', file=sys.stderr)
        return 1

    import uvicorn

    from .app import create_app

    # No access log: a file's address holds the ticket that opens it.
    uvicorn.run(create_app(args.data, settings, behind_proxy=behind_proxy,
                           cloudflare=args.cloudflare or _is_on('HAVRESAC_CLOUDFLARE')),
                host=args.host, port=port, access_log=False, log_level='info', timeout_graceful_shutdown=3)
    return 0


def _from(name: str, usual: str) -> Path:
    return Path(os.environ.get(name) or Path.home() / '.eponine' / usual)


def _is_on(name: str) -> bool:
    return os.environ.get(name, '') in ('1', 'true', 'yes')
