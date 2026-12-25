"""Eponine: relays the questions Claude Code sessions and other tools
queue for people, to wherever those people answer them, and back.

    eponine serve [--host 127.0.0.1] [--port 7390] [--behind-proxy] [--access-team TEAM --access-aud TAG]
    eponine person add NAME
    eponine person email NAME EMAIL   (the email Cloudflare Access signs them in as)
    eponine person discord NAME ID|none (their Discord user id, to mention them in a project's channel)
    eponine password NAME         (asks for it; or reads one line from a pipe)
    eponine key add NAME --kind session|client [--scopes see,answer|lists:publish|lists:read] --label LABEL
    eponine key list NAME
    eponine key revoke ID
    eponine retention NAME ROOT DAYS
    eponine backup FOLDER [--keep 14]
    eponine backup-watch NAME|off (whom to notify when backups stop; sends a test)
    eponine backup-copied [--stop] (what copies backups elsewhere says so, each time)
    eponine team add TEAM | list
    eponine team member TEAM PERSON [--admin] | remove TEAM PERSON
    eponine team retention TEAM DAYS|default

Every command takes --db PATH first; the default is
~/.eponine/eponine.sqlite3 (or ~/.docket-server/docket.sqlite3 where one
was made before the rename), or EPONINE_DB. serve's port is EPONINE_PORT
when it is set; its Cloudflare Access team and AUD tag are
EPONINE_ACCESS_TEAM and EPONINE_ACCESS_AUD. With EPONINE_BACKUPS set to a
folder, it copies its database there once a day. With EPONINE_FILES_URL set
to a Havresac's address, items can have files (docs/havresac.md). Each setting's former name,
DOCKET_..., is still read when the new one isn't set.
"""

from __future__ import annotations

import argparse
from typing import Any, Literal
import getpass
import ipaddress
import secrets
import socket
import sqlite3
import sys
from pathlib import Path

from .access import AccessGate
from .migrations import DatabaseNotWritable, DatabaseTooNew
from .oidc import OidcProvider
from .settings import env, env_name, origin
from .store import Store, odd_scopes

PREFIX = {'session': 'dks_', 'client': 'dkc_'}
#: The shortest password the server takes.
MIN_PASSWORD = 12
#: Away from 8765 and the ports common tools default to, which are often taken.
DEFAULT_PORT = 7390
#: How long a stopping server gives open requests to end, in seconds. A page
#: holds one open for as long as it is shown, and Docker allows ten in all.
STOP_WITHIN = 3


def default_db() -> Path:
    configured = env('DB')
    if configured:
        # A container's database, named before the rename, beside the new
        # name and not yet replaced by it: keep using it.
        path, former = Path(configured), Path(configured).with_name('docket.sqlite3')
        return former if path.name == 'eponine.sqlite3' and not path.exists() and former.exists() else path
    # Kept where it was before the rename, if it is there.
    former = Path.home() / '.docket-server' / 'docket.sqlite3'
    if former.exists():
        return former
    folder = Path.home() / '.eponine'
    folder.mkdir(parents=True, exist_ok=True)
    return folder / 'eponine.sqlite3'


def default_port() -> int | None:
    """EPONINE_PORT when it is set, else DEFAULT_PORT; None when the
    setting is not a port number."""
    configured = env('PORT')
    if not configured:
        return DEFAULT_PORT
    return int(configured) if configured.isdigit() and 0 < int(configured) < 65536 else None


def is_free(host: str, port: int) -> bool:
    """Whether nothing listens on the port yet. Checked before starting, so a
    clash is told in words rather than as a socket error."""
    family = socket.AF_INET6 if ':' in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        # Windows lets a second program bind a port another already holds
        # unless the first asks for it alone; asking for it alone here makes
        # the check see the clash.
        if sys.platform == 'win32':
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            # Elsewhere, a port lately released by closed connections
            # (TIME_WAIT) would fail a bare bind though nothing listens; the
            # server itself asks to reuse it, so the check does too. A port a
            # program really listens on still fails the bind.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def is_loopback(host: str) -> bool:
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='eponine', description=(__doc__ or '').split('\n\n')[0])
    parser.add_argument('--db', type=Path, default=None, help='the database file')
    commands = parser.add_subparsers(dest='command', required=True)

    serve = commands.add_parser('serve', help='run the server')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=None, help=f'default: EPONINE_PORT, or {DEFAULT_PORT}')
    serve.add_argument('--tls-cert')
    serve.add_argument('--tls-key')
    serve.add_argument('--behind-proxy', action='store_true', default=None,
                       help='plain HTTP on any address, because only a proxy or tunnel that encrypts can reach it '
                            '(as in a container whose port is published to 127.0.0.1); or EPONINE_BEHIND_PROXY=1')
    serve.add_argument('--cloudflare', action='store_true',
                       help="requests come through Cloudflare, so its header names each caller; or EPONINE_CLOUDFLARE=1 "
                            '(implied by Cloudflare Access)')
    serve.add_argument('--access-team', default=None,
                       help='sign in through Cloudflare Access: the Cloudflare One team name (or EPONINE_ACCESS_TEAM)')
    serve.add_argument('--access-aud', default=None,
                       help="the Access application's AUD tag (or EPONINE_ACCESS_AUD)")
    serve.add_argument('--apns-key', default=None,
                       help="notify a native app through Apple: its .p8 key file (or EPONINE_APNS_KEY_FILE); with "
                            "--apns-key-id, --apns-team-id and --apns-topic (or EPONINE_APNS_KEY_ID, _TEAM_ID, _TOPIC)")
    serve.add_argument('--apns-key-id', default=None)
    serve.add_argument('--apns-team-id', default=None)
    serve.add_argument('--apns-topic', default=None, help="the app's bundle id")
    serve.add_argument('--oidc-issuer', default=None,
                       help='sign in through an OpenID Connect provider: its issuer, https://... (or EPONINE_OIDC_ISSUER); '
                            'the client secret comes from EPONINE_OIDC_SECRET only')
    serve.add_argument('--oidc-client-id', default=None, help='the client id registered there (or EPONINE_OIDC_CLIENT_ID)')
    serve.add_argument('--oidc-name', default=None, help='what the sign-in button calls it, such as Google (or EPONINE_OIDC_NAME)')

    person = commands.add_parser('person', help='people').add_subparsers(dest='action', required=True)
    person.add_parser('add').add_argument('name')
    person_email = person.add_parser('email')
    person_email.add_argument('name')
    person_email.add_argument('email')
    person_discord = person.add_parser('discord')
    person_discord.add_argument('name')
    person_discord.add_argument('discord_id')

    commands.add_parser('password', help="set a person's password, for signing in from a browser").add_argument('name')

    key = commands.add_parser('key', help='keys').add_subparsers(dest='action', required=True)
    key_add = key.add_parser('add')
    key_add.add_argument('name', help='the person the key acts for')
    key_add.add_argument('--kind', choices=sorted(PREFIX), required=True)
    key_add.add_argument('--scopes', default='', help='for a client key: see, or see,answer; for issue lists alone, lists:publish or lists:read')
    key_add.add_argument('--label', required=True, help='which device or program holds it')
    key.add_parser('list').add_argument('name')
    key.add_parser('revoke').add_argument('id', type=int)

    team = commands.add_parser('team', help='teams').add_subparsers(dest='action', required=True)
    team.add_parser('add').add_argument('team')
    team.add_parser('list')
    team_member = team.add_parser('member', help='add a person, or change whether they are an admin')
    team_member.add_argument('team')
    team_member.add_argument('person')
    team_member.add_argument('--admin', action='store_true')
    team_remove = team.add_parser('remove')
    team_remove.add_argument('team')
    team_remove.add_argument('person')
    team_days = team.add_parser('retention', help="the team's default retention, or 'default' for the server's")
    team_days.add_argument('team')
    team_days.add_argument('days')

    copy = commands.add_parser('backup', help='copy the database, safely while the server runs')
    copy.add_argument('folder', type=Path)
    copy.add_argument('--keep', type=int, default=14, help='how many copies to keep there (default: 14)')

    watch = commands.add_parser('backup-watch', help='whom to notify when backups stop; sends them a test')
    watch.add_argument('name', help="a person, or 'off'")
    copied = commands.add_parser('backup-copied', help='say that a backup was just copied off this server, so that '
                                                       'the server can warn when that stops')
    copied.add_argument('--stop', action='store_true', help='such copies are no longer made: stop expecting them')

    retention = commands.add_parser('retention', help='how long a project keeps what is settled')
    retention.add_argument('name')
    retention.add_argument('root', help="the project's root, as its sessions report it (or, for a session that "
                                        "reports none, its repository's folder)")
    retention.add_argument('days', type=int)

    args = parser.parse_args(argv)
    db = args.db or default_db()

    try:
        if args.command == 'serve':
            return serve_command(args, db)
        if args.command == 'backup':
            return backup_command(args, db)
        store = Store(db)
        try:
            if args.command == 'backup-watch':
                return backup_watch_command(store, args.name)
            if args.command == 'backup-copied':
                return backup_copied_command(store, args.stop)
            return admin(store, args)
        finally:
            store.close()
    except (DatabaseNotWritable, DatabaseTooNew) as error:
        print(f'{db}: {error}.', file=sys.stderr)
        return 1


def backup_command(args: argparse.Namespace, db: Path) -> int:
    from .backup import backup

    if args.keep < 1:
        print('Keep at least one copy.', file=sys.stderr)
        return 1
    try:
        print(f'Copied to {backup(db, args.folder, args.keep)}')
    except (OSError, sqlite3.Error) as error:
        print(f'Could not back up {db}: {error}', file=sys.stderr)
        return 1
    return 0


def backup_watch_command(store: Store, name: str) -> int:
    from .backup import WARNED, WATCHER, tell
    from .push import Pusher

    if name == 'off':
        store.note(WATCHER, None)
        for which in ('daily', 'elsewhere'):
            store.note(WARNED + which, None)
        print('Nobody is notified when backups stop.')
        return 0
    found = store.person_by_name(name)
    if found is None:
        print(f'No person named {name}. Add one with: eponine person add {name}', file=sys.stderr)
        return 1
    apple = apns_sender(argparse.Namespace(apns_key=None, apns_key_id=None, apns_team_id=None, apns_topic=None))
    if apple is False:
        return 1
    store.note(WATCHER, str(found['id']))
    # Whoever was told before, this person hasn't been.
    for which in ('daily', 'elsewhere'):
        store.note(WARNED + which, None)
    # Tried now, while someone is looking. This program ends at once, so what
    # fails isn't tried again.
    reached = tell(store, Pusher(store, apns=apple, later=lambda seconds, do: None), found['id'],
                   'This is a test. You will be told here if backups stop.')
    print(f"{name} is notified when backups stop. A test went to {reached} device{'' if reached == 1 else 's'}.")
    if not reached:
        print('No device of theirs took it: turn on notifications on one of them, then run this again.', file=sys.stderr)
        return 1
    return 0


def backup_copied_command(store: Store, stop: bool) -> int:
    from .backup import COPIED, ELSEWHERE_LATE

    if stop:
        store.note(COPIED, None)
        print('Copies elsewhere are no longer expected.')
        return 0
    store.note(COPIED, str(store.now()))
    print(f'Noted. The server warns if it hears of no other within {ELSEWHERE_LATE / 86400:.0f} days.')
    return 0


def admin(store: Store, args: argparse.Namespace) -> int:
    if args.command == 'team':
        return team_command(store, args)

    if args.command == 'person' and args.action == 'discord':
        from .discord import USER_ID

        found = store.person_by_name(args.name)
        if found is None:
            print(f'No person named {args.name}. Add one with: eponine person add {args.name}', file=sys.stderr)
            return 1
        value = args.discord_id.strip()
        if value.lower() == 'none':
            store.set_discord_id(found['id'], None)
            print(f"{args.name} won't be mentioned in Discord notices.")
            return 0
        if not USER_ID.fullmatch(value):
            print(f"{value!r} is not a Discord user id: in Discord, turn on Developer Mode, then right-click "
                  'the person and Copy User ID (a long number).', file=sys.stderr)
            return 1
        store.set_discord_id(found['id'], value)
        print(f'{args.name} is mentioned as Discord user {value} in stakeholder notices.')
        return 0

    if args.command == 'person' and args.action == 'email':
        found = store.person_by_name(args.name)
        if found is None:
            print(f'No person named {args.name}. Add one with: eponine person add {args.name}', file=sys.stderr)
            return 1
        if '@' not in args.email or any(char.isspace() for char in args.email.strip()):
            print(f'{args.email!r} is not an email address.', file=sys.stderr)
            return 1
        other = store.person_by_email(args.email)
        if other is not None and other['id'] != found['id']:
            print(f"{args.email} is already {other['name']}'s.", file=sys.stderr)
            return 1
        store.set_email(found['id'], args.email)
        print(f'{args.name} signs in through Cloudflare Access as {args.email.strip()}.')
        return 0

    if args.command == 'person':
        if store.person_by_name(args.name) is not None:
            print(f'{args.name} already exists.', file=sys.stderr)
            return 1
        store.add_person(args.name)
        print(f'Added {args.name}.')
        return 0

    if args.command == 'key' and args.action == 'revoke':
        if not store.revoke_key(args.id):
            print(f'No active key {args.id}.', file=sys.stderr)
            return 1
        print(f'Revoked key {args.id}.')
        return 0

    found = store.person_by_name(args.name)
    if found is None:
        print(f'No person named {args.name}. Add one with: eponine person add {args.name}', file=sys.stderr)
        return 1

    if args.command == 'password':
        password = read_password()
        if password is None:
            return 1
        store.set_password(found['id'], password)
        print(f'Set the password for {args.name}.')
        return 0

    if args.command == 'retention':
        if args.days < 1:
            print('Retention is at least one day.', file=sys.stderr)
            return 1
        store.set_retention(found['id'], args.root, args.days)
        print(f'{args.root}: kept {args.days} days.')
        return 0

    if args.action == 'list':
        for row in store.keys_of(found['id']):
            state = 'revoked' if row['revoked_at'] else 'active'
            print(f"{row['id']:>4}  {row['kind']:<8} {row['scopes'] or '-':<12} {state:<8} {row['label']}")
        return 0

    scopes = {scope for scope in args.scopes.split(',') if scope}
    odd = odd_scopes(args.kind, scopes)
    if odd is not None:
        print(f'{odd[0].upper()}{odd[1:]}.', file=sys.stderr)
        return 1
    secret = PREFIX[args.kind] + secrets.token_urlsafe(32)
    key_id = store.add_key(found['id'], args.label, args.kind, scopes, secret)
    print(f'Key {key_id} for {args.name} ({args.label}). It is shown once; store it where it belongs:')
    print(secret)
    return 0


def team_command(store: Store, args: argparse.Namespace) -> int:
    """The server operator's side of teams: making them, and their first
    admins. After that, a team's admins manage it from the page or API."""
    if args.action == 'list':
        for row in store.all_teams():
            members = ', '.join(f"{one['name']}{' (admin)' if one['is_admin'] else ''}" for one in store.members_of(row['id']))
            days = row['retention_days'] or 'default'
            print(f"{row['name']}: keeps {days} days; {members or 'no members'}")
        return 0
    if args.action == 'add':
        if store.team_by_name(args.team) is not None:
            print(f'{args.team} already exists.', file=sys.stderr)
            return 1
        store.add_team(args.team)
        print(f'Added team {args.team}. Give it an admin: eponine team member {args.team} NAME --admin')
        return 0
    found = store.team_by_name(args.team)
    if found is None:
        print(f'No team named {args.team}.', file=sys.stderr)
        return 1
    if args.action == 'retention':
        if args.days == 'default':
            store.set_team_retention(found['id'], None)
            print(f'{args.team} keeps what the server keeps by default.')
            return 0
        if not args.days.isdigit() or not 1 <= int(args.days) <= 3650:
            print('Retention is a number of days from 1 to 3650, or default.', file=sys.stderr)
            return 1
        store.set_team_retention(found['id'], int(args.days))
        print(f'{args.team} keeps {args.days} days, unless a project says otherwise.')
        return 0
    person = store.person_by_name(args.person)
    if person is None:
        print(f'No person named {args.person}.', file=sys.stderr)
        return 1
    current = store.membership(found['id'], person['id'])
    if args.action == 'member':
        if current is not None and current['is_admin'] and not args.admin and store.admins_of(found['id']) == 1:
            print(f'{args.person} is the team\'s only admin: make another admin first.', file=sys.stderr)
            return 1
        store.set_member(found['id'], person['id'], args.admin)
        print(f"{args.person} is in {args.team}{' as an admin' if args.admin else ''}.")
        return 0
    if current is None:
        print(f'{args.person} is not in {args.team}.', file=sys.stderr)
        return 1
    if current['is_admin'] and store.admins_of(found['id']) == 1:
        print(f'{args.person} is the team\'s only admin: make another admin first.', file=sys.stderr)
        return 1
    store.remove_member(found['id'], person['id'])
    print(f'{args.person} left {args.team}.')
    return 0


def read_password() -> str | None:
    """A new password: typed twice at a terminal, without echo, or one line
    from a pipe. Never taken as an argument, where the shell's history and the
    process list would keep it."""
    if sys.stdin.isatty():
        password = getpass.getpass('New password: ')
        if getpass.getpass('Again: ') != password:
            print('The two did not match. Nothing changed.', file=sys.stderr)
            return None
    else:
        password = sys.stdin.readline().rstrip('\r\n')
    if len(password) < MIN_PASSWORD:
        print(f'A password is at least {MIN_PASSWORD} characters. Nothing changed.', file=sys.stderr)
        return None
    return password


def access_gate(args: argparse.Namespace) -> AccessGate | Literal[False] | None:
    """The Cloudflare Access check, when both its settings are given; None
    when neither is; False, having said why, when only one is or one is bad."""
    team = args.access_team or env('ACCESS_TEAM') or None
    aud = args.access_aud or env('ACCESS_AUD') or None
    if team is None and aud is None:
        return None
    if team is None or aud is None:
        print('Cloudflare Access needs both the team (--access-team) and the AUD tag (--access-aud).', file=sys.stderr)
        return False
    try:
        return AccessGate(team, aud)
    except ValueError as error:
        print(f'Cloudflare Access: {error}.', file=sys.stderr)
        return False


def apns_sender(args: argparse.Namespace) -> Any:
    """Apple's push service, when its four settings are given; None when
    none is; False, having said why, when some are missing or wrong."""
    given = {
        'key file': args.apns_key or env('APNS_KEY_FILE'),
        'key id': args.apns_key_id or env('APNS_KEY_ID'),
        'team id': args.apns_team_id or env('APNS_TEAM_ID'),
        'topic': args.apns_topic or env('APNS_TOPIC'),
    }
    if not any(given.values()):
        return None
    missing = [name for name, value in given.items() if not value]
    if missing:
        print(f"Apple push needs all four settings; missing: {', '.join(missing)}.", file=sys.stderr)
        return False
    from .apns import ApnsSender

    try:
        return ApnsSender.from_file(given['key file'], given['key id'], given['team id'], given['topic'])
    except (OSError, ValueError) as error:
        print(f'Apple push: {error}.', file=sys.stderr)
        return False


def oidc_provider(args: argparse.Namespace) -> OidcProvider | Literal[False] | None:
    """The OpenID Connect provider, when its issuer is given; None when not;
    False, having said why, when the rest is missing."""
    issuer = args.oidc_issuer or env('OIDC_ISSUER') or None
    if issuer is None:
        return None
    client_id = args.oidc_client_id or env('OIDC_CLIENT_ID')
    secret = env('OIDC_SECRET')
    name = args.oidc_name or env('OIDC_NAME') or 'your identity provider'
    if not client_id or not secret:
        print('OpenID Connect needs the client id (--oidc-client-id) and the secret in EPONINE_OIDC_SECRET.',
              file=sys.stderr)
        return False
    try:
        return OidcProvider(issuer, client_id, secret, name=name)
    except ValueError as error:
        print(f'OpenID Connect: {error}.', file=sys.stderr)
        return False


def serve_command(args: argparse.Namespace, db: Path) -> int:
    has_tls = bool(args.tls_cert and args.tls_key)
    behind_proxy = bool(args.behind_proxy) or env('BEHIND_PROXY') in ('1', 'true', 'yes')
    if not is_loopback(args.host) and not has_tls and not behind_proxy:
        # Plain HTTP only on this machine, behind something that encrypts
        # (Cloudflare Tunnel, a reverse proxy). Anywhere else, keys would cross
        # the network in the clear.
        print(f'Refusing to serve plain HTTP on {args.host}. Listen on 127.0.0.1 behind a tunnel or proxy, '
              'give --tls-cert and --tls-key, or, when only a proxy or tunnel can reach this address (as in a '
              'container), say so with --behind-proxy.', file=sys.stderr)
        return 1
    if behind_proxy and not is_loopback(args.host):
        print(f'Serving plain HTTP on {args.host}: safe only while nothing but the proxy or tunnel can reach it.',
              file=sys.stderr)

    port = args.port if args.port is not None else default_port()
    if port is None:
        print(f"{env_name('PORT')} is {env('PORT')!r}, not a port number.", file=sys.stderr)
        return 1
    if not is_free(args.host, port):
        print(f'Port {port} on {args.host} is already in use by another program. '
              'Choose another with --port, or set EPONINE_PORT.', file=sys.stderr)
        return 1

    gate = access_gate(args)
    if gate is False:
        return 1
    provider = oidc_provider(args)
    if provider is False:
        return 1
    apple = apns_sender(args)
    if apple is False:
        return 1

    try:
        address = env('FILES_URL') and origin(env('FILES_URL'))
        inner = env('FILES_INNER') and origin(env('FILES_INNER'))
        pages = env('PAGES_URL') and origin(env('PAGES_URL'))
    except ValueError as error:
        print(f'EPONINE_FILES_URL, EPONINE_FILES_INNER or EPONINE_PAGES_URL {error}, and is not.', file=sys.stderr)
        return 1

    import uvicorn

    from .api.files import Files
    from .app import create_app

    from .push import Pusher
    from .store import Store as _Store

    pusher = Pusher(_Store(':memory:'), apns=apple or None)
    uvicorn.run(create_app(db, access=gate or None, behind_proxy=behind_proxy, oidc=provider or None, pusher=pusher,
                           backups=env('BACKUPS') or None, files=Files(address, inner or None, pages=pages or None) if address else None,
                           cloudflare=bool(args.cloudflare) or env('CLOUDFLARE') in ('1', 'true', 'yes')),
                timeout_graceful_shutdown=STOP_WITHIN, host=args.host, port=port,
                ssl_certfile=args.tls_cert, ssl_keyfile=args.tls_key, log_level='info')
    return 0
