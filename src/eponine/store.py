"""The server's data, in one SQLite file.

People, their keys, the targets that ask (a CC-Docket session, another tool),
the mirror of each target's items, the responses people send back, per-project
retention, and the audit log. One connection, guarded by a lock: every
operation here is short, and the server runs as one process.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL,
  moved_on TEXT NOT NULL DEFAULT 'review' CHECK (moved_on IN ('review', 'correction')),
  created_at REAL NOT NULL,
  password_hash TEXT
);
CREATE TABLE IF NOT EXISTS keys (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES people(id),
  label TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('session', 'client')),
  scopes TEXT NOT NULL,
  hash TEXT UNIQUE NOT NULL,
  created_at REAL NOT NULL,
  revoked_at REAL,
  last_used_at REAL,
  expires_at REAL
);
CREATE TABLE IF NOT EXISTS signing_keys (
  key_id INTEGER PRIMARY KEY REFERENCES keys(id),
  public_key TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL,
  retention_days INTEGER,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS team_members (
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES people(id),
  is_admin INTEGER NOT NULL DEFAULT 0,
  added_at REAL NOT NULL,
  PRIMARY KEY (team_id, person_id)
);
CREATE TABLE IF NOT EXISTS apns_devices (
  token TEXT PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES people(id),
  key_id INTEGER NOT NULL REFERENCES keys(id),
  environment TEXT NOT NULL CHECK (environment IN ('production', 'sandbox')),
  show_text INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS shares (
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL REFERENCES people(id),
  machine TEXT NOT NULL,
  root TEXT NOT NULL,
  person_id INTEGER REFERENCES people(id),
  team_id INTEGER REFERENCES teams(id) ON DELETE CASCADE,
  can_answer INTEGER NOT NULL DEFAULT 0,
  straight_through INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  CHECK ((person_id IS NULL) != (team_id IS NULL))
);
CREATE TABLE IF NOT EXISTS server_settings (
  name TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS push_subscriptions (
  endpoint TEXT PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES people(id),
  key_id INTEGER NOT NULL REFERENCES keys(id),
  p256dh TEXT NOT NULL,
  auth TEXT NOT NULL,
  show_text INTEGER NOT NULL DEFAULT 0,
  origin TEXT NOT NULL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS stakeholder_questions (
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL REFERENCES people(id),
  machine TEXT NOT NULL,
  root TEXT NOT NULL,
  target_id TEXT,
  title TEXT NOT NULL,
  context TEXT NOT NULL,
  options TEXT NOT NULL,
  recommend TEXT,
  addressees TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('draft', 'out', 'decided', 'withdrawn')),
  created_at REAL NOT NULL,
  sent_at REAL,
  decided_at REAL,
  decision TEXT,
  decided_from INTEGER
);
CREATE TABLE IF NOT EXISTS stakeholder_answers (
  id INTEGER PRIMARY KEY,
  question_id INTEGER NOT NULL REFERENCES stakeholder_questions(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES people(id),
  key_id INTEGER NOT NULL,
  choice TEXT,
  text TEXT NOT NULL,
  answered_at REAL NOT NULL,
  UNIQUE (question_id, person_id)
);
CREATE TABLE IF NOT EXISTS decision_deliveries (
  target_id TEXT NOT NULL,
  question_id INTEGER NOT NULL,
  PRIMARY KEY (target_id, question_id)
);
CREATE TABLE IF NOT EXISTS project_settings (
  owner_id INTEGER NOT NULL REFERENCES people(id),
  machine TEXT NOT NULL,
  root TEXT NOT NULL,
  approve_each INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (owner_id, machine, root)
);
CREATE TABLE IF NOT EXISTS services (
  person_id INTEGER NOT NULL REFERENCES people(id),
  tool TEXT NOT NULL,
  name TEXT NOT NULL,
  registered_at REAL NOT NULL,
  PRIMARY KEY (person_id, tool)
);
CREATE TABLE IF NOT EXISTS project_mutes (
  person_id INTEGER NOT NULL REFERENCES people(id),
  owner_id INTEGER NOT NULL REFERENCES people(id),
  machine TEXT NOT NULL,
  root TEXT NOT NULL,
  created_at REAL NOT NULL,
  PRIMARY KEY (person_id, owner_id, machine, root)
);
CREATE TABLE IF NOT EXISTS push_notified (
  device TEXT NOT NULL,
  target_id TEXT NOT NULL,
  item_id TEXT NOT NULL,
  PRIMARY KEY (device, target_id, item_id)
);
CREATE TABLE IF NOT EXISTS device_codes (
  hash TEXT PRIMARY KEY,
  user_code TEXT UNIQUE NOT NULL,
  label TEXT NOT NULL,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  person_id INTEGER REFERENCES people(id),
  decided_at REAL,
  approved INTEGER,
  key_id INTEGER
);
CREATE TABLE IF NOT EXISTS targets (
  id TEXT PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES people(id),
  tool TEXT NOT NULL,
  session_id TEXT NOT NULL,
  name TEXT NOT NULL,
  cwd TEXT NOT NULL,
  root TEXT NOT NULL,
  repo_root TEXT,
  machine TEXT NOT NULL,
  key_id INTEGER NOT NULL,
  connected_at REAL NOT NULL,
  last_seen REAL NOT NULL,
  ended_at REAL,
  UNIQUE (person_id, tool, session_id)
);
CREATE TABLE IF NOT EXISTS items (
  target_id TEXT NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  fingerprint TEXT NOT NULL,
  status TEXT NOT NULL,
  body TEXT NOT NULL,
  position INTEGER NOT NULL,
  updated_at REAL NOT NULL,
  PRIMARY KEY (target_id, id)
);
CREATE TABLE IF NOT EXISTS retired_items (
  target_id TEXT NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  fingerprint TEXT NOT NULL,
  PRIMARY KEY (target_id, id)
);
CREATE TABLE IF NOT EXISTS responses (
  id TEXT PRIMARY KEY,
  target_id TEXT NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
  item_id TEXT NOT NULL,
  item_revision INTEGER NOT NULL,
  person_id INTEGER NOT NULL,
  key_id INTEGER NOT NULL,
  client TEXT NOT NULL,
  action TEXT NOT NULL,
  body TEXT NOT NULL,
  as_correction INTEGER NOT NULL DEFAULT 0,
  sent_at REAL,
  received_at REAL NOT NULL,
  delivered_at REAL,
  state TEXT NOT NULL,
  conflict TEXT,
  reason TEXT,
  outcome TEXT,
  settled_at REAL
);
CREATE INDEX IF NOT EXISTS responses_by_target ON responses (target_id, state);
CREATE TABLE IF NOT EXISTS projects (
  person_id INTEGER NOT NULL,
  root TEXT NOT NULL,
  retention_days INTEGER NOT NULL,
  PRIMARY KEY (person_id, root)
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY,
  at REAL NOT NULL,
  person_id INTEGER,
  key_id INTEGER,
  action TEXT NOT NULL,
  target_id TEXT,
  item_id TEXT,
  response_id TEXT,
  detail TEXT
);
"""

DEFAULT_RETENTION_DAYS = 30
#: A session not heard from for this long is taken to have ended without
#: saying so. Long enough for a computer left closed over a holiday week.
VANISHED_AFTER = 7 * 86400

#: Columns added after a table was first made, with their definitions: an
#: older database gets them when it is opened.
ADDED_COLUMNS = {
    'people': {'password_hash': 'TEXT', 'email': 'TEXT', 'discord_id': 'TEXT'},
    'project_settings': {'discord_webhook': 'TEXT'},
    'decision_deliveries': {'offered_at': 'REAL', 'seen_at': 'REAL'},
    'keys': {'expires_at': 'REAL'},
    'targets': {'project': 'TEXT'},
    'responses': {'signed': 'TEXT', 'signature': 'TEXT', 'signer': 'TEXT', 'signer_key': 'TEXT', 'answered_by': 'TEXT',
                  'waiting': 'TEXT'},
    'apns_devices': {'notify_at': 'TEXT', 'badge': 'TEXT', 'last_badge': 'INTEGER'},
    'shares': {'stakeholder': 'INTEGER NOT NULL DEFAULT 0'},
    'push_subscriptions': {'notify_at': 'TEXT'},
    'device_codes': {'kind': "TEXT NOT NULL DEFAULT 'session'", 'scopes': "TEXT NOT NULL DEFAULT ''"},
}

#: scrypt's cost: 2**14 rounds of 8-block mixing, about 16 MiB and tens of
#: milliseconds a try. Kept in each hash, so it can rise without a migration.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
#: A device code's letters: no vowels, so no words, and none easily misread.
USER_CODE_LETTERS = 'BCDFGHJKLMNPQRSTVWXZ'

#: Which items notify a device when it doesn't say.
DEFAULT_NOTIFY_AT = 'medium'

#: States a response can be in. `pending`: waiting for its target. `delivered`:
#: handed to the target, its outcome not yet reported. `accepted`: the target
#: applied it. `review`: held for the person (a conflict, or the target
#: rejected it). `dismissed`, `superseded`: settled without being applied.
OPEN_STATES = ('pending', 'delivered')


@dataclass(frozen=True)
class Key:
    id: int
    person_id: int
    label: str
    kind: str
    scopes: frozenset[str]
    expires_at: float | None = None


def hash_key(secret: str) -> str:
    """Keys are long random strings, so a plain SHA-256 is enough to store them."""
    return hashlib.sha256(secret.encode('utf-8')).hexdigest()


def hash_password(password: str, salt: bytes | None = None, n: int = SCRYPT_N, r: int = SCRYPT_R,
                  p: int = SCRYPT_P) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode('utf-8'), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)
    return f'scrypt${n}${r}${p}${salt.hex()}${digest.hex()}'


def password_matches(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith('scrypt$'):
        # Spend the same time as a real check, so a missing account or
        # password doesn't answer faster than a wrong one.
        hash_password(password)
        return False
    _, n, r, p, salt, _digest = stored.split('$')
    again = hash_password(password, bytes.fromhex(salt), int(n), int(r), int(p))
    return hmac.compare_digest(again, stored)


def new_user_code() -> str:
    letters = ''.join(secrets.choice(USER_CODE_LETTERS) for _ in range(8))
    return f'{letters[:4]}-{letters[4:]}'


def same_project(one: str, other: str) -> bool:
    """Whether two project roots are the same project. A Windows path (a
    drive letter, or a share) compares without regard to letter case, as its
    file system does; any other compares exactly. A macOS path, whose usual
    file system ignores case too, can't be told apart from a Linux one here."""
    if one == other:
        return True
    windows = re.compile(r'^([A-Za-z]:[\\/]|\\\\)')
    return bool(windows.match(one) and windows.match(other)) and one.casefold() == other.casefold()


def project_of(target: sqlite3.Row) -> str:
    """The project a target belongs to: what it sent as its project, or for
    a sender that sends none, its repository's folder, else its own."""
    keys = target.keys()
    return (('project' in keys and target['project']) or target['repo_root'] or target['root'])


def target_id_of(person_id: int, tool: str, session_id: str) -> str:
    raw = f'{person_id}\x1f{tool}\x1f{session_id}'.encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:24]


def fingerprint_of(item: dict[str, Any]) -> str:
    """What an answer depends on: its kind, title and content, not its state."""
    material = {'kind': item.get('kind'), 'title': item.get('title'), 'content': item.get('content')}
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


class Store:
    def __init__(self, path: str | Path, now: Callable[[], float] = time.time) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA foreign_keys = ON')
        if str(path) != ':memory:':
            self._db.execute('PRAGMA journal_mode = WAL')
        self._db.executescript(SCHEMA)
        for table, columns in ADDED_COLUMNS.items():
            have = {row['name'] for row in self._db.execute(f'PRAGMA table_info({table})')}
            for column, definition in columns.items():
                if column not in have:
                    self._db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
        # Made after the columns, which an older database only now has.
        self._db.execute('CREATE UNIQUE INDEX IF NOT EXISTS people_by_email ON people (email COLLATE NOCASE)')

    def now(self) -> float:
        return self._now()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- low level -------------------------------------------------------------

    def _all(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(args)).fetchall()

    def _one(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, tuple(args)).fetchone()

    def _run(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, tuple(args))

    def audit(
        self,
        action: str,
        *,
        person_id: int | None = None,
        key_id: int | None = None,
        target_id: str | None = None,
        item_id: str | None = None,
        response_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self._run(
            'INSERT INTO audit (at, person_id, key_id, action, target_id, item_id, response_id, detail)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (self.now(), person_id, key_id, action, target_id, item_id, response_id,
             None if detail is None else json.dumps(detail, ensure_ascii=False)),
        )

    # -- people and keys --------------------------------------------------------

    def add_person(self, name: str) -> int:
        cursor = self._run('INSERT INTO people (name, created_at) VALUES (?, ?)', (name, self.now()))
        person_id = int(cursor.lastrowid or 0)
        self.audit('person.add', person_id=person_id, detail={'name': name})
        return person_id

    def person_by_name(self, name: str) -> sqlite3.Row | None:
        return self._one('SELECT * FROM people WHERE name = ?', (name,))

    def _name_of(self, person_id: int) -> str | None:
        row = self._one('SELECT name FROM people WHERE id = ?', (person_id,))
        return None if row is None else str(row['name'])

    def person(self, person_id: int) -> sqlite3.Row | None:
        return self._one('SELECT * FROM people WHERE id = ?', (person_id,))

    def set_moved_on(self, person_id: int, choice: str) -> None:
        self._run('UPDATE people SET moved_on = ? WHERE id = ?', (choice, person_id))
        self.audit('person.moved_on', person_id=person_id, detail={'moved_on': choice})

    def set_password(self, person_id: int, password: str) -> None:
        self._run('UPDATE people SET password_hash = ? WHERE id = ?', (hash_password(password), person_id))
        self.audit('person.password', person_id=person_id)

    def set_email(self, person_id: int, email: str) -> None:
        """The email a person signs in with through Cloudflare Access."""
        self._run('UPDATE people SET email = ? WHERE id = ?', (email.strip(), person_id))
        self.audit('person.email', person_id=person_id, detail={'email': email.strip()})

    def set_discord_id(self, person_id: int, discord_id: str | None) -> None:
        """A person's Discord user id, for mentioning them in a project's channel."""
        self._run('UPDATE people SET discord_id = ? WHERE id = ?', (discord_id, person_id))
        self.audit('person.discord', person_id=person_id, detail={'set': discord_id is not None})

    def person_by_email(self, email: str) -> sqlite3.Row | None:
        return self._one('SELECT * FROM people WHERE email = ? COLLATE NOCASE', (email.strip(),))

    def person_for_password(self, name: str, password: str) -> sqlite3.Row | None:
        """The person, when the name and password are theirs. Every failure
        looks the same from outside, and takes as long."""
        person = self.person_by_name(name)
        ok = password_matches(password, None if person is None else person['password_hash'])
        return person if ok and person is not None else None

    def add_key(self, person_id: int, label: str, kind: str, scopes: Iterable[str], secret: str,
                expires_at: float | None = None) -> int:
        cursor = self._run(
            'INSERT INTO keys (person_id, label, kind, scopes, hash, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (person_id, label, kind, ','.join(sorted(set(scopes))), hash_key(secret), self.now(), expires_at),
        )
        key_id = int(cursor.lastrowid or 0)
        self.audit('key.add', person_id=person_id, key_id=key_id,
                   detail={'label': label, 'kind': kind, 'expires_at': expires_at})
        return key_id

    def rename_browser_keys(self, name_of: Callable[[str], str]) -> None:
        """Browser keys were once named "browser (how): <whole user-agent>";
        now they're named as a person would say it ("Safari on Mac"). Renames
        the old ones, once: a new name has no "browser" prefix to match."""
        for row in self._all("SELECT id, label FROM keys WHERE kind = 'client' AND label LIKE 'browser%: %'"
                             " AND (label LIKE '%Mozilla/%' OR label LIKE '%: unknown browser')"):
            self._run('UPDATE keys SET label = ? WHERE id = ?', (name_of(row['label'].split(': ', 1)[1]), row['id']))

    def key_row(self, key_id: int) -> sqlite3.Row | None:
        return self._one('SELECT id, person_id, label, kind, scopes, created_at, revoked_at, last_used_at, expires_at'
                         ' FROM keys WHERE id = ?', (key_id,))

    def keys_of(self, person_id: int) -> list[sqlite3.Row]:
        return self._all('SELECT id, label, kind, scopes, created_at, revoked_at, last_used_at, expires_at FROM keys'
                         ' WHERE person_id = ? ORDER BY id', (person_id,))

    def revoke_key(self, key_id: int) -> bool:
        row = self._one('SELECT person_id FROM keys WHERE id = ? AND revoked_at IS NULL', (key_id,))
        if row is None:
            return False
        self._run('UPDATE keys SET revoked_at = ? WHERE id = ?', (self.now(), key_id))
        self.audit('key.revoke', person_id=row['person_id'], key_id=key_id)
        return True

    def key_for(self, secret: str) -> Key | None:
        row = self._one('SELECT * FROM keys WHERE hash = ? AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > ?)',
                        (hash_key(secret), self.now()))
        if row is None:
            return None
        self._run('UPDATE keys SET last_used_at = ? WHERE id = ?', (self.now(), row['id']))
        scopes = frozenset(scope for scope in row['scopes'].split(',') if scope)
        return Key(id=row['id'], person_id=row['person_id'], label=row['label'], kind=row['kind'], scopes=scopes,
                   expires_at=row['expires_at'])

    def key_works(self, key_id: int) -> bool:
        """Whether a key let in earlier would still be let in now: for a request
        that stays open, which was only checked when it began."""
        return self._one('SELECT 1 FROM keys WHERE id = ? AND revoked_at IS NULL'
                         ' AND (expires_at IS NULL OR expires_at > ?)', (key_id, self.now())) is not None

    def revoke_key_secret(self, secret: str) -> bool:
        """Revokes the key a secret belongs to: how a browser signs out."""
        row = self._one('SELECT id FROM keys WHERE hash = ? AND revoked_at IS NULL', (hash_key(secret),))
        return row is not None and self.revoke_key(row['id'])

    # -- signing keys: a device's key for signing its responses --------------------

    def set_signing_key(self, key: Key, public_key: str, fingerprint: str) -> None:
        self._run('INSERT INTO signing_keys (key_id, public_key, fingerprint, created_at) VALUES (?, ?, ?, ?)'
                  ' ON CONFLICT (key_id) DO UPDATE SET public_key = excluded.public_key,'
                  ' fingerprint = excluded.fingerprint, created_at = excluded.created_at',
                  (key.id, public_key, fingerprint, self.now()))
        self.audit('signing_key.set', person_id=key.person_id, key_id=key.id, detail={'fingerprint': fingerprint})

    def signing_key(self, key_id: int) -> sqlite3.Row | None:
        return self._one('SELECT * FROM signing_keys WHERE key_id = ?', (key_id,))

    def answerers_for(self, owner_id: int) -> list[int]:
        """Whose answers may reach an owner's sessions: the owner's own, and
        those of anyone a share lets answer, directly or through a team."""
        people = {owner_id}
        for share in self._all('SELECT * FROM shares WHERE owner_id = ? AND can_answer = 1 AND stakeholder = 0',
                               (owner_id,)):
            if share['person_id'] is not None:
                people.add(share['person_id'])
            else:
                people.update(row['person_id'] for row in self._all(
                    'SELECT person_id FROM team_members WHERE team_id = ?', (share['team_id'],)))
        return sorted(people)

    def owners_reached_by(self, person_id: int) -> list[int]:
        """Whose sessions a person's answers may reach: their own, and every
        owner whose share lets them answer."""
        return sorted({person_id} | {share['owner_id'] for share in self.shares_reaching(person_id)
                                     if share['can_answer']})

    def devices_for(self, owner_id: int) -> list[dict[str, Any]]:
        """The signing devices whose answers may reach an owner's sessions,
        for a session to trust before any answer comes."""
        people = self.answerers_for(owner_id)
        rows = self._all(
            'SELECT s.fingerprint, s.public_key, s.created_at, k.label, p.name FROM signing_keys s'
            ' JOIN keys k ON k.id = s.key_id JOIN people p ON p.id = k.person_id'
            f' WHERE k.person_id IN ({",".join("?" * len(people))}) AND k.revoked_at IS NULL'
            ' AND (k.expires_at IS NULL OR k.expires_at > ?) ORDER BY s.created_at',
            (*people, self.now()))
        return [{'fingerprint': row['fingerprint'], 'signerKey': row['public_key'], 'person': row['name'],
                 'label': row['label'], 'registeredAt': row['created_at']} for row in rows]

    def devices_at(self, owner_id: int) -> float | None:
        """When devices_for last changed: a device registered, its key was
        revoked, or a share let someone new answer. A session that saw an
        older time asks for the list again."""
        people = self.answerers_for(owner_id)
        row = self._one(
            'SELECT MAX(MAX(s.created_at, COALESCE(k.revoked_at, 0))) AS at FROM signing_keys s'
            f' JOIN keys k ON k.id = s.key_id WHERE k.person_id IN ({",".join("?" * len(people))})', tuple(people))
        shared = self._one('SELECT MAX(created_at) AS at FROM shares WHERE owner_id = ? AND can_answer = 1'
                           ' AND stakeholder = 0',
                           (owner_id,))
        times = [float(found['at']) for found in (row, shared) if found is not None and found['at'] is not None]
        return max(times) if times else None

    # -- teams ----------------------------------------------------------------------

    def add_team(self, name: str) -> int:
        cursor = self._run('INSERT INTO teams (name, created_at) VALUES (?, ?)', (name, self.now()))
        team_id = int(cursor.lastrowid or 0)
        self.audit('team.add', detail={'team': team_id, 'name': name})
        return team_id

    def team_by_name(self, name: str) -> sqlite3.Row | None:
        return self._one('SELECT * FROM teams WHERE name = ?', (name,))

    def team(self, team_id: int) -> sqlite3.Row | None:
        return self._one('SELECT * FROM teams WHERE id = ?', (team_id,))

    def teams_of(self, person_id: int) -> list[sqlite3.Row]:
        return self._all('SELECT t.*, m.is_admin FROM teams t JOIN team_members m ON m.team_id = t.id'
                         ' WHERE m.person_id = ? ORDER BY t.name', (person_id,))

    def all_teams(self) -> list[sqlite3.Row]:
        return self._all('SELECT * FROM teams ORDER BY name')

    def members_of(self, team_id: int) -> list[sqlite3.Row]:
        return self._all('SELECT p.id, p.name, m.is_admin, m.added_at FROM team_members m'
                         ' JOIN people p ON p.id = m.person_id WHERE m.team_id = ? ORDER BY p.name', (team_id,))

    def membership(self, team_id: int, person_id: int) -> sqlite3.Row | None:
        return self._one('SELECT * FROM team_members WHERE team_id = ? AND person_id = ?', (team_id, person_id))

    def set_member(self, team_id: int, person_id: int, is_admin: bool, by: int | None = None) -> None:
        """Adds a person to a team, or changes whether they are its admin."""
        self._run('INSERT INTO team_members (team_id, person_id, is_admin, added_at) VALUES (?, ?, ?, ?)'
                  ' ON CONFLICT (team_id, person_id) DO UPDATE SET is_admin = excluded.is_admin',
                  (team_id, person_id, int(is_admin), self.now()))
        self.audit('team.member', person_id=by, detail={'team': team_id, 'member': person_id, 'admin': is_admin})

    def remove_member(self, team_id: int, person_id: int, by: int | None = None) -> None:
        self._run('DELETE FROM team_members WHERE team_id = ? AND person_id = ?', (team_id, person_id))
        self.audit('team.remove', person_id=by, detail={'team': team_id, 'member': person_id})

    def admins_of(self, team_id: int) -> int:
        row = self._one('SELECT COUNT(*) AS n FROM team_members WHERE team_id = ? AND is_admin = 1', (team_id,))
        return int(row['n']) if row is not None else 0

    def set_team_retention(self, team_id: int, days: int | None, by: int | None = None) -> None:
        self._run('UPDATE teams SET retention_days = ? WHERE id = ?', (days, team_id))
        self.audit('team.retention', person_id=by, detail={'team': team_id, 'days': days})

    # -- sharing: a person's project, seen (and perhaps answered) by others -------
    #
    # A share names one of its owner's projects, on its machine, and a person
    # or a team. It lets them see the project's sessions and, with can_answer,
    # answer them; with straight_through those answers reach the session
    # without waiting for the owner's OK. A session's own calls (its queue, its
    # answers, its end) stay its owner's.

    def add_share(self, owner_id: int, machine: str, root: str, *, person_id: int | None = None,
                  team_id: int | None = None, can_answer: bool = False, straight_through: bool = False,
                  stakeholder: bool = False) -> int:
        """A share of a project's sessions; or, with `stakeholder`, of its
        stakeholder questions alone, granting nothing over its sessions."""
        if stakeholder:
            can_answer = straight_through = False
        # Shared again with the same person or team: the share changes to what
        # is asked now. (Being a stakeholder is another share of its own.)
        for known in self._all('SELECT * FROM shares WHERE owner_id = ? AND machine = ? AND person_id IS ? AND team_id IS ?'
                               ' AND stakeholder = ?', (owner_id, machine, person_id, team_id, int(stakeholder))):
            if same_project(known['root'], root):
                self._run('UPDATE shares SET can_answer = ?, straight_through = ? WHERE id = ?',
                          (int(can_answer), int(can_answer and straight_through), known['id']))
                self.audit('share.change', person_id=owner_id, detail={'share': known['id'], 'answer': can_answer,
                                                                       'through': straight_through})
                return int(known['id'])
        cursor = self._run(
            'INSERT INTO shares (owner_id, machine, root, person_id, team_id, can_answer, straight_through, created_at,'
            ' stakeholder) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (owner_id, machine, root, person_id, team_id, int(can_answer), int(can_answer and straight_through),
             self.now(), int(stakeholder)))
        share_id = int(cursor.lastrowid or 0)
        self.audit('share.add', person_id=owner_id, detail={'share': share_id, 'machine': machine, 'root': root,
                                                            'person': person_id, 'team': team_id,
                                                            'answer': can_answer, 'through': straight_through,
                                                            'stakeholder': stakeholder})
        return share_id

    def people_of_share(self, share: sqlite3.Row) -> list[int]:
        """Whom a share reaches: its person, or its team's members."""
        if share['person_id'] is not None:
            return [share['person_id']]
        return [row['person_id'] for row in self._all('SELECT person_id FROM team_members WHERE team_id = ?',
                                                      (share['team_id'],))]

    def share(self, share_id: int) -> sqlite3.Row | None:
        return self._one('SELECT * FROM shares WHERE id = ?', (share_id,))

    def remove_share(self, share_id: int, by: int) -> None:
        self._run('DELETE FROM shares WHERE id = ?', (share_id,))
        self.audit('share.remove', person_id=by, detail={'share': share_id})

    def shares_given(self, owner_id: int) -> list[sqlite3.Row]:
        return self._all('SELECT s.*, p.name AS person_name, t.name AS team_name FROM shares s'
                         ' LEFT JOIN people p ON p.id = s.person_id LEFT JOIN teams t ON t.id = s.team_id'
                         ' WHERE s.owner_id = ? ORDER BY s.root, s.id', (owner_id,))

    def shares_reaching(self, person_id: int, stakeholder: bool | None = False) -> list[sqlite3.Row]:
        """Every share that reaches a person: to them, or to a team they're in.
        By default only shares of a project's sessions; `stakeholder` True for
        stakeholder shares alone, None for both."""
        kind = '' if stakeholder is None else f' AND s.stakeholder = {int(stakeholder)}'
        return self._all('SELECT s.*, o.name AS owner_name FROM shares s JOIN people o ON o.id = s.owner_id'
                         ' WHERE (s.person_id = ? OR s.team_id IN (SELECT team_id FROM team_members WHERE person_id = ?))'
                         + kind, (person_id, person_id))

    def access_to(self, target: sqlite3.Row, person_id: int) -> dict[str, Any] | None:
        """What a person may do with a target: own it, or see it (and perhaps
        answer) through a share. None when it isn't theirs to see. Several
        shares reaching one person combine: the most generous wins."""
        if target['person_id'] == person_id:
            return {'role': 'owner', 'answer': True, 'through': True}
        root = project_of(target)
        found = None
        for share in self.shares_reaching(person_id):
            if share['owner_id'] != target['person_id'] or share['machine'] != target['machine']:
                continue
            if not same_project(share['root'], root):
                continue
            found = found or {'role': 'shared', 'answer': False, 'through': False, 'owner': share['owner_name'],
                              'muted': self.is_muted(person_id, target)}
            found['answer'] = found['answer'] or bool(share['can_answer'])
            found['through'] = found['through'] or bool(share['straight_through'])
        return found

    def visible_targets(self, person_id: int) -> list[tuple[sqlite3.Row, dict[str, Any]]]:
        """A person's own targets, then those shared with them."""
        seen = [(target, {'role': 'owner', 'answer': True, 'through': True}) for target in self.targets_of(person_id)]
        owners = {share['owner_id'] for share in self.shares_reaching(person_id)} - {person_id}
        for owner in owners:
            for target in self.targets_of(owner):
                access = self.access_to(target, person_id)
                if access is not None:
                    seen.append((target, access))
        return seen

    def register_service(self, person_id: int, tool: str, name: str) -> None:
        """What a person's service (a target's tool) is called to people."""
        known = self._one('SELECT name FROM services WHERE person_id = ? AND tool = ?', (person_id, tool))
        if known is not None and known['name'] == name:
            return
        self._run('INSERT INTO services (person_id, tool, name, registered_at) VALUES (?, ?, ?, ?)'
                  ' ON CONFLICT (person_id, tool) DO UPDATE SET name = excluded.name,'
                  ' registered_at = excluded.registered_at', (person_id, tool, name, self.now()))
        self.audit('service.register', person_id=person_id, detail={'tool': tool, 'name': name})

    def service_name(self, person_id: int, tool: str) -> str:
        """The name a person's service registered; its tool id until it has."""
        row = self._one('SELECT name FROM services WHERE person_id = ? AND tool = ?', (person_id, tool))
        return str(row['name']) if row else tool

    def is_muted(self, person_id: int, target: sqlite3.Row) -> bool:
        """Whether a person muted notifications from the shared project a
        target belongs to."""
        root = project_of(target)
        return any(same_project(row['root'], root) for row in self._all(
            'SELECT root FROM project_mutes WHERE person_id = ? AND owner_id = ? AND machine = ?',
            (person_id, target['person_id'], target['machine'])))

    def set_muted(self, person_id: int, target: sqlite3.Row, muted: bool) -> None:
        """Mutes, or unmutes, the shared project a target belongs to, for one
        person: its items still show, but notify none of their devices."""
        root = project_of(target)
        for row in self._all('SELECT root FROM project_mutes WHERE person_id = ? AND owner_id = ? AND machine = ?',
                             (person_id, target['person_id'], target['machine'])):
            if same_project(row['root'], root):
                self._run('DELETE FROM project_mutes WHERE person_id = ? AND owner_id = ? AND machine = ? AND root = ?',
                          (person_id, target['person_id'], target['machine'], row['root']))
        if muted:
            self._run('INSERT INTO project_mutes (person_id, owner_id, machine, root, created_at) VALUES (?, ?, ?, ?, ?)',
                      (person_id, target['person_id'], target['machine'], root, self.now()))
        self.audit('project.mute' if muted else 'project.unmute', person_id=person_id, target_id=target['id'])

    def to_notify(self, target: sqlite3.Row) -> list[int]:
        """Whose devices are told of a target's new items: its owner, and
        everyone a share lets answer who hasn't muted the project. Someone who
        may only see it is not notified: there is nothing for them to do."""
        people = []
        for person_id in self.audience_of(target):
            access = self.access_to(target, person_id)
            if access is not None and access['answer'] and not access.get('muted'):
                people.append(person_id)
        return people

    def audience_of(self, target: sqlite3.Row) -> list[int]:
        """Everyone who may see a target: its owner, and whoever a share reaches."""
        people = {target['person_id']}
        for share in self._all('SELECT * FROM shares WHERE owner_id = ? AND machine = ? AND stakeholder = 0',
                               (target['person_id'], target['machine'])):
            if not same_project(share['root'], project_of(target)):
                continue
            if share['person_id'] is not None:
                people.add(share['person_id'])
            else:
                people.update(row['person_id'] for row in self._all(
                    'SELECT person_id FROM team_members WHERE team_id = ?', (share['team_id'],)))
        return sorted(people)

    # -- stakeholder questions: what to build, for the people who decide it -------
    #
    # A stakeholder question belongs to a project (its owner, machine and root),
    # not to a session. Its stakeholders are the people a stakeholder share
    # reaches; such a share grants nothing over the project's sessions.

    def project_root_of(self, owner_id: int, machine: str, root: str) -> str:
        """The project's root as first stored for this owner and machine, so
        one project keeps one key whatever letter case a session reports."""
        for row in self._all('SELECT DISTINCT root FROM stakeholder_questions WHERE owner_id = ? AND machine = ?'
                             ' UNION SELECT root FROM project_settings WHERE owner_id = ? AND machine = ?',
                             (owner_id, machine, owner_id, machine)):
            if same_project(row['root'], root):
                return str(row['root'])
        return root

    def stakeholders_of(self, owner_id: int, machine: str, root: str) -> list[int]:
        """The people a project's stakeholder shares reach."""
        people: set[int] = set()
        for share in self._all('SELECT * FROM shares WHERE owner_id = ? AND machine = ? AND stakeholder = 1',
                               (owner_id, machine)):
            if not same_project(share['root'], root):
                continue
            if share['person_id'] is not None:
                people.add(share['person_id'])
            else:
                people.update(row['person_id'] for row in self._all(
                    'SELECT person_id FROM team_members WHERE team_id = ?', (share['team_id'],)))
        return sorted(people - {owner_id})

    def approves_each(self, owner_id: int, machine: str, root: str) -> bool:
        """Whether the project's stakeholder questions wait for its owner to
        send them (the default), or go out at once under standing approval."""
        for row in self._all('SELECT root, approve_each FROM project_settings WHERE owner_id = ? AND machine = ?',
                             (owner_id, machine)):
            if same_project(row['root'], root):
                return bool(row['approve_each'])
        return True

    def discord_webhook(self, owner_id: int, machine: str, root: str) -> str | None:
        """The channel webhook a project's stakeholder notices go to, if any."""
        for row in self._all('SELECT root, discord_webhook FROM project_settings WHERE owner_id = ? AND machine = ?',
                             (owner_id, machine)):
            if same_project(row['root'], root):
                return row['discord_webhook'] or None
        return None

    def set_discord_webhook(self, owner_id: int, machine: str, root: str, webhook: str | None) -> None:
        root = self.project_root_of(owner_id, machine, root)
        self._run('INSERT INTO project_settings (owner_id, machine, root, discord_webhook) VALUES (?, ?, ?, ?)'
                  ' ON CONFLICT (owner_id, machine, root) DO UPDATE SET discord_webhook = excluded.discord_webhook',
                  (owner_id, machine, root, webhook))
        self.audit('stakeholder.discord', person_id=owner_id, detail={'machine': machine, 'root': root,
                                                                      'set': webhook is not None})

    def set_approves_each(self, owner_id: int, machine: str, root: str, approve_each: bool) -> None:
        root = self.project_root_of(owner_id, machine, root)
        self._run('INSERT INTO project_settings (owner_id, machine, root, approve_each) VALUES (?, ?, ?, ?)'
                  ' ON CONFLICT (owner_id, machine, root) DO UPDATE SET approve_each = excluded.approve_each',
                  (owner_id, machine, root, int(approve_each)))
        self.audit('stakeholder.settings', person_id=owner_id, detail={'machine': machine, 'root': root,
                                                                       'approve_each': approve_each})

    def add_stakeholder_question(self, owner_id: int, machine: str, root: str, target_id: str | None, *,
                                 title: str, context: str, options: list[str], recommend: str | None,
                                 addressees: list[int], state: str) -> int:
        now = self.now()
        cursor = self._run(
            'INSERT INTO stakeholder_questions (owner_id, machine, root, target_id, title, context, options, recommend,'
            ' addressees, state, created_at, sent_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (owner_id, machine, self.project_root_of(owner_id, machine, root), target_id, title, context,
             json.dumps(options), recommend, json.dumps(addressees), state, now, now if state == 'out' else None))
        question_id = int(cursor.lastrowid or 0)
        self.audit('stakeholder.ask', person_id=owner_id, target_id=target_id,
                   detail={'question': question_id, 'state': state, 'addressees': addressees})
        return question_id

    def stakeholder_question(self, question_id: int) -> sqlite3.Row | None:
        return self._one('SELECT * FROM stakeholder_questions WHERE id = ?', (question_id,))

    def edit_stakeholder_question(self, question_id: int, **fields: Any) -> None:
        """Changes a question's own fields: title, context, options (a list),
        recommend, addressees (a list of ids), state."""
        columns = {name: (json.dumps(value) if name in ('options', 'addressees') else value)
                   for name, value in fields.items()}
        assignments = ', '.join(f'{name} = ?' for name in columns)
        self._run(f'UPDATE stakeholder_questions SET {assignments} WHERE id = ?', (*columns.values(), question_id))

    def send_stakeholder_question(self, question_id: int, by: int) -> bool:
        """A draft goes out. False when it is no longer a draft."""
        changed = self._run("UPDATE stakeholder_questions SET state = 'out', sent_at = ? WHERE id = ? AND state = 'draft'",
                            (self.now(), question_id)).rowcount
        if changed:
            self.audit('stakeholder.send', person_id=by, detail={'question': question_id})
        return changed > 0

    def withdraw_stakeholder_question(self, question_id: int, by: int) -> bool:
        changed = self._run("UPDATE stakeholder_questions SET state = 'withdrawn' WHERE id = ?"
                            " AND state IN ('draft', 'out')", (question_id,)).rowcount
        if changed:
            self.audit('stakeholder.withdraw', person_id=by, detail={'question': question_id})
        return changed > 0

    def answer_stakeholder_question(self, question_id: int, key: Key, choice: str | None, text: str) -> int:
        """A stakeholder's answer; a second one from them replaces the first."""
        self._run('INSERT INTO stakeholder_answers (question_id, person_id, key_id, choice, text, answered_at)'
                  ' VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (question_id, person_id) DO UPDATE SET'
                  ' key_id = excluded.key_id, choice = excluded.choice, text = excluded.text,'
                  ' answered_at = excluded.answered_at',
                  (question_id, key.person_id, key.id, choice, text, self.now()))
        row = self._one('SELECT id FROM stakeholder_answers WHERE question_id = ? AND person_id = ?',
                        (question_id, key.person_id))
        self.audit('stakeholder.answer', person_id=key.person_id, key_id=key.id, detail={'question': question_id})
        return int(row['id']) if row else 0

    def stakeholder_answers(self, question_id: int) -> list[sqlite3.Row]:
        return self._all('SELECT a.*, p.name AS person_name FROM stakeholder_answers a JOIN people p ON p.id = a.person_id'
                         ' WHERE a.question_id = ? ORDER BY a.answered_at', (question_id,))

    def decide_stakeholder_question(self, question_id: int, decision: str, from_answer: int | None, by: int) -> bool:
        """The owner's decision, in their words or a stakeholder's. Only a
        question that is out can be decided, once."""
        changed = self._run("UPDATE stakeholder_questions SET state = 'decided', decided_at = ?, decision = ?,"
                            " decided_from = ? WHERE id = ? AND state = 'out'",
                            (self.now(), decision, from_answer, question_id)).rowcount
        if changed:
            self.audit('stakeholder.decide', person_id=by, detail={'question': question_id, 'from': from_answer})
        return changed > 0

    def stakeholder_questions_for(self, person_id: int) -> list[sqlite3.Row]:
        """A person's own projects' questions, and those sent to them as a
        stakeholder (while they still are one)."""
        own = self._all('SELECT * FROM stakeholder_questions WHERE owner_id = ? ORDER BY id DESC LIMIT 500', (person_id,))
        theirs = [row for row in self._all(
            "SELECT * FROM stakeholder_questions WHERE owner_id != ? AND state IN ('out', 'decided')"
            ' ORDER BY id DESC LIMIT 500', (person_id,))
            if person_id in json.loads(row['addressees'])
            and person_id in self.stakeholders_of(row['owner_id'], row['machine'], row['root'])]
        return own + theirs

    def decisions_of(self, owner_id: int, machine: str, root: str, limit: int = 50) -> list[sqlite3.Row]:
        """A project's decisions, oldest first: the latest `limit` of them."""
        rows = [row for row in self._all(
            "SELECT * FROM stakeholder_questions WHERE owner_id = ? AND machine = ? AND state = 'decided'"
            ' ORDER BY decided_at DESC', (owner_id, machine)) if same_project(row['root'], root)]
        return list(reversed(rows[:limit]))

    def take_decisions(self, target: sqlite3.Row, reoffer_after: float) -> list[sqlite3.Row]:
        """The project's decisions this session hasn't said it has, except any
        offered so lately that its word may still be on the way. A reply can
        be lost on a dropped connection, so being offered is not being told:
        only decisions_seen settles it."""
        now = self.now()
        settled = {row['question_id'] for row in self._all(
            'SELECT question_id FROM decision_deliveries WHERE target_id = ? AND (seen_at IS NOT NULL OR offered_at > ?)',
            (target['id'], now - reoffer_after))}
        due = [row for row in self.decisions_of(target['person_id'], target['machine'], project_of(target))
               if row['id'] not in settled]
        for row in due:
            self._run('INSERT INTO decision_deliveries (target_id, question_id, offered_at) VALUES (?, ?, ?)'
                      ' ON CONFLICT (target_id, question_id) DO UPDATE SET offered_at = excluded.offered_at',
                      (target['id'], row['id'], now))
        return due

    def decisions_seen(self, target: sqlite3.Row, question_ids: Iterable[int]) -> int:
        """The session has these decisions of its project: they aren't offered
        to it again. Returns how many it named that are its project's."""
        now = self.now()
        theirs = {row['id'] for row in self.decisions_of(target['person_id'], target['machine'], project_of(target))}
        named = theirs & set(question_ids)
        for question_id in named:
            self._run('INSERT INTO decision_deliveries (target_id, question_id, offered_at, seen_at) VALUES (?, ?, ?, ?)'
                      ' ON CONFLICT (target_id, question_id) DO UPDATE SET seen_at = excluded.seen_at',
                      (target['id'], question_id, now, now))
        return len(named)

    # -- the server's own settings ------------------------------------------------

    def setting(self, name: str, make: Callable[[], str]) -> str:
        """A value the server makes once and keeps, such as its push keys."""
        row = self._one('SELECT value FROM server_settings WHERE name = ?', (name,))
        if row is not None:
            return str(row['value'])
        self._run('INSERT OR IGNORE INTO server_settings (name, value) VALUES (?, ?)', (name, make()))
        return str(self._one('SELECT value FROM server_settings WHERE name = ?', (name,))['value'])  # type: ignore[index]

    # -- push subscriptions: notifications to a device ----------------------------

    def subscribe(self, key: Key, endpoint: str, p256dh: str, auth: str, show_text: bool, origin: str,
                  notify_at: str | None = None) -> str:
        """A device's push subscription, held for the key it signed in with:
        revoking that key ends its notifications. `notify_at` None keeps what
        the device had (medium for a new one). Returns its notify_at."""
        self._run(
            'INSERT INTO push_subscriptions (endpoint, person_id, key_id, p256dh, auth, show_text, origin, created_at,'
            ' notify_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (endpoint) DO UPDATE SET'
            ' person_id = excluded.person_id, key_id = excluded.key_id, p256dh = excluded.p256dh, auth = excluded.auth,'
            ' show_text = excluded.show_text, origin = excluded.origin,'
            ' notify_at = COALESCE(excluded.notify_at, notify_at)',
            (endpoint, key.person_id, key.id, p256dh, auth, int(show_text), origin, self.now(), notify_at),
        )
        self.audit('push.subscribe', person_id=key.person_id, key_id=key.id,
                   detail={'show_text': show_text, 'notify_at': notify_at})
        row = self._one('SELECT notify_at FROM push_subscriptions WHERE endpoint = ?', (endpoint,))
        return (row['notify_at'] if row else None) or DEFAULT_NOTIFY_AT

    def unsubscribe(self, person_id: int, endpoint: str) -> bool:
        removed = self._run('DELETE FROM push_subscriptions WHERE endpoint = ? AND person_id = ?',
                            (endpoint, person_id)).rowcount
        return removed > 0

    def drop_subscription(self, endpoint: str) -> None:
        """The push service says the subscription is gone."""
        self._run('DELETE FROM push_subscriptions WHERE endpoint = ?', (endpoint,))

    def add_apns_device(self, key: Key, token: str, environment: str, show_text: bool,
                        notify_at: str | None = None) -> str:
        """A native app's device token, held for the key it signed in with:
        revoking that key ends its notifications. `notify_at` None keeps what
        the device had (medium for a new one). Returns its notify_at."""
        self._run('INSERT INTO apns_devices (token, person_id, key_id, environment, show_text, created_at, notify_at)'
                  ' VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (token) DO UPDATE SET person_id = excluded.person_id,'
                  ' key_id = excluded.key_id, environment = excluded.environment, show_text = excluded.show_text,'
                  ' notify_at = COALESCE(excluded.notify_at, notify_at)',
                  (token.lower(), key.person_id, key.id, environment, int(show_text), self.now(), notify_at))
        self.audit('push.apns', person_id=key.person_id, key_id=key.id,
                   detail={'environment': environment, 'notify_at': notify_at})
        row = self._one('SELECT notify_at FROM apns_devices WHERE token = ?', (token.lower(),))
        return (row['notify_at'] if row else None) or DEFAULT_NOTIFY_AT

    def set_apns_badge(self, token: str, badge: str | None) -> str:
        """A device's badge setting; None keeps what it had (all for a new one)."""
        if badge is not None:
            self._run('UPDATE apns_devices SET badge = ? WHERE token = ?', (badge, token.lower()))
        row = self._one('SELECT badge FROM apns_devices WHERE token = ?', (token.lower(),))
        return (row['badge'] if row else None) or 'all'

    def people_with_apps(self) -> list[int]:
        return [row['person_id'] for row in self._all('SELECT DISTINCT person_id FROM apns_devices')]

    def note_badge(self, token: str, count: int) -> None:
        self._run('UPDATE apns_devices SET last_badge = ? WHERE token = ?', (count, token.lower()))

    def unanswered(self, person_id: int) -> dict[str, int]:
        """What waits for a person to answer, by kind: open questions and tasks
        in sessions still running, in their own projects and in those shared
        with them to answer (not muted), with no answer on its way or held, and not set aside. What
        Claude moved on from doesn't count, nor does anything they may only see."""
        counts = {'question': 0, 'task': 0}
        for target, access in self.visible_targets(person_id):
            if target['ended_at'] is not None or not access['answer'] or access.get('muted'):
                continue
            for item in self.items_of(target['id']):
                meta = item.get('meta') or {}
                if item.get('status') != 'open' or meta.get('isDeferred') is True or item.get('kind') not in counts:
                    continue
                if self.unsettled_response_for(target['id'], item['id']) is None:
                    counts[item['kind']] += 1
        return counts

    def first_notice(self, device: str, target_id: str, item_id: str) -> bool:
        """Records that a device was told of an item. True only the first
        time: each item notifies a device at most once."""
        return self._run('INSERT OR IGNORE INTO push_notified (device, target_id, item_id) VALUES (?, ?, ?)',
                         (device, target_id, item_id)).rowcount > 0

    def unnotice(self, device: str, target_id: str, item_ids: Iterable[str]) -> None:
        """The notification didn't arrive after all: the device wasn't told."""
        for item_id in item_ids:
            self._run('DELETE FROM push_notified WHERE device = ? AND target_id = ? AND item_id = ?',
                      (device, target_id, item_id))

    def forget_notices(self, target_id: str, keep: Iterable[str]) -> None:
        """Items no longer queued need no record of who was told of them."""
        kept = list(keep)
        self._run(f'DELETE FROM push_notified WHERE target_id = ? AND item_id NOT IN ({",".join("?" * len(kept))})'
                  if kept else 'DELETE FROM push_notified WHERE target_id = ?', (target_id, *kept))

    def remove_apns_device(self, person_id: int, token: str) -> None:
        self._run('DELETE FROM apns_devices WHERE token = ? AND person_id = ?', (token.lower(), person_id))

    def drop_apns_device(self, token: str) -> None:
        """Apple says the device token is gone."""
        self._run('DELETE FROM apns_devices WHERE token = ?', (token.lower(),))

    def apns_devices_of(self, person_id: int) -> list[sqlite3.Row]:
        return self._all(
            'SELECT d.* FROM apns_devices d JOIN keys k ON k.id = d.key_id WHERE d.person_id = ?'
            ' AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at > ?)', (person_id, self.now()))

    def subscriptions_of(self, person_id: int) -> list[sqlite3.Row]:
        """A person's subscriptions whose keys still work."""
        return self._all(
            'SELECT s.* FROM push_subscriptions s JOIN keys k ON k.id = s.key_id WHERE s.person_id = ?'
            ' AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at > ?)', (person_id, self.now()))

    # -- device codes: signing in a machine that can't show a page ----------------

    def start_device(self, label: str, lifetime: float, kind: str = 'session',
                     scopes: Iterable[str] = ()) -> tuple[str, str]:
        """A new request to sign a device in: the secret it polls with, and
        the short code its person approves in a browser. A machine running
        Claude Code asks for a session key; an app, such as a phone's, for a
        client key with the scopes it needs."""
        device_code = secrets.token_urlsafe(32)
        while True:
            user_code = new_user_code()
            if self._one('SELECT 1 FROM device_codes WHERE user_code = ?', (user_code,)) is None:
                break
        now = self.now()
        self._run('INSERT INTO device_codes (hash, user_code, label, created_at, expires_at, kind, scopes)'
                  ' VALUES (?, ?, ?, ?, ?, ?, ?)',
                  (hash_key(device_code), user_code, label, now, now + lifetime, kind, ','.join(sorted(set(scopes)))))
        self.audit('device.start', detail={'label': label, 'user_code': user_code, 'kind': kind})
        return device_code, user_code

    def device_by_user_code(self, user_code: str) -> sqlite3.Row | None:
        """An undecided, unexpired request, by the code a person typed.
        Case and the dash are forgiven."""
        letters = ''.join(char for char in user_code.upper() if char.isalnum())
        if len(letters) != 8:
            return None
        return self._one('SELECT * FROM device_codes WHERE user_code = ? AND decided_at IS NULL AND expires_at > ?',
                         (f'{letters[:4]}-{letters[4:]}', self.now()))

    def decide_device(self, user_code: str, person_id: int, approved: bool) -> sqlite3.Row | None:
        row = self.device_by_user_code(user_code)
        if row is None:
            return None
        self._run('UPDATE device_codes SET person_id = ?, decided_at = ?, approved = ? WHERE hash = ?',
                  (person_id, self.now(), int(approved), row['hash']))
        self.audit('device.approve' if approved else 'device.deny', person_id=person_id,
                   detail={'label': row['label'], 'user_code': row['user_code']})
        return row

    def take_device_key(self, device_code: str) -> tuple[str, str | None]:
        """What a polling machine learns: `pending`, `denied`, `expired`, or
        `approved` with its new session key. The key is made here, on the
        first poll after approval, and handed over once: the server never
        holds it in the clear. Polling again after that answers `expired`."""
        row = self._one('SELECT * FROM device_codes WHERE hash = ?', (hash_key(device_code),))
        if row is None or row['key_id'] is not None:
            return 'expired', None
        if row['decided_at'] is None:
            return ('expired', None) if row['expires_at'] <= self.now() else ('pending', None)
        if not row['approved']:
            return 'denied', None
        kind = row['kind'] or 'session'
        scopes = {scope for scope in (row['scopes'] or '').split(',') if scope}
        secret = ('dks_' if kind == 'session' else 'dkc_') + secrets.token_urlsafe(32)
        key_id = self.add_key(row['person_id'], row['label'], kind, scopes, secret)
        claimed = self._run('UPDATE device_codes SET key_id = ? WHERE hash = ? AND key_id IS NULL',
                            (key_id, row['hash'])).rowcount
        if claimed != 1:
            # Two polls raced: the other one has the key; this one's is void.
            self.revoke_key(key_id)
            return 'expired', None
        return 'approved', secret

    # -- targets and their items ------------------------------------------------

    def connect_target(self, key: Key, tool: str, session_id: str, name: str, cwd: str, root: str,
                       repo_root: str | None, machine: str, project: str | None = None) -> str:
        target_id = target_id_of(key.person_id, tool, session_id)
        now = self.now()
        self._run(
            'INSERT INTO targets (id, person_id, tool, session_id, name, cwd, root, repo_root, machine, project,'
            ' key_id, connected_at, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
            ' ON CONFLICT (id) DO UPDATE SET name = excluded.name, cwd = excluded.cwd, root = excluded.root,'
            ' repo_root = excluded.repo_root, machine = excluded.machine, project = excluded.project,'
            ' key_id = excluded.key_id, connected_at = excluded.connected_at, last_seen = excluded.last_seen,'
            ' ended_at = NULL',
            (target_id, key.person_id, tool, session_id, name, cwd, root, repo_root, machine, project, key.id,
             now, now),
        )
        # What the target held when it last ran, it may have lost: offer it again.
        self._run('UPDATE responses SET state = ?, delivered_at = NULL'
                  ' WHERE target_id = ? AND state = ? AND waiting IS NOT NULL', ('pending', target_id, 'delivered'))
        self.audit('target.connect', person_id=key.person_id, key_id=key.id, target_id=target_id,
                   detail={'tool': tool, 'name': name, 'machine': machine})
        return target_id

    def target(self, target_id: str) -> sqlite3.Row | None:
        return self._one('SELECT * FROM targets WHERE id = ?', (target_id,))

    def targets_of(self, person_id: int) -> list[sqlite3.Row]:
        return self._all('SELECT * FROM targets WHERE person_id = ? ORDER BY last_seen DESC', (person_id,))

    def touch_target(self, target_id: str) -> None:
        # One taken for ended (see purge) that asks again was only away. One
        # that said goodbye may have a request still open: that ends nothing.
        now = self.now()
        self._run('UPDATE targets SET last_seen = ?, ended_at = CASE WHEN ended_at < ? THEN NULL ELSE ended_at END'
                  ' WHERE id = ?', (now, now - 86400, target_id))

    def end_target(self, target_id: str, key: Key) -> None:
        """Marks a target ended. What waits for it stays: a resumed session
        keeps its id, reconnects as the same target, and takes it then."""
        self._run('UPDATE targets SET ended_at = ?, last_seen = ? WHERE id = ?', (self.now(), self.now(), target_id))
        self.audit('target.end', person_id=key.person_id, key_id=key.id, target_id=target_id)

    def unsettled_response_for(self, target_id: str, item_id: str) -> dict[str, Any] | None:
        """The newest response to an item that isn't settled yet: waiting,
        with the session, or held for review."""
        row = self._one('SELECT * FROM responses WHERE target_id = ? AND item_id = ? AND state IN (?, ?, ?)'
                        ' ORDER BY received_at DESC', (target_id, item_id, 'pending', 'delivered', 'review'))
        return None if row is None else response_of(row)

    def replace_items(self, target_id: str, items: list[dict[str, Any]]) -> None:
        """Takes a target's whole queue. An item's revision counts up when what
        an answer depends on changes; an item no longer sent is gone. Its last
        revision is remembered, so if its id is used again for something else
        the count goes on from there, and an answer to what it was before is
        never taken for an answer to what it is now."""
        now = self.now()
        with self._lock:
            known = {row['id']: row for row in self._db.execute(
                'SELECT id, revision, fingerprint FROM retired_items WHERE target_id = ?'
                ' UNION ALL SELECT id, revision, fingerprint FROM items WHERE target_id = ?', (target_id, target_id))}
            self._db.execute('BEGIN')
            try:
                staying = {item['id'] for item in items}
                self._db.executemany(
                    'INSERT INTO retired_items (target_id, id, revision, fingerprint) VALUES (?, ?, ?, ?)'
                    ' ON CONFLICT (target_id, id) DO UPDATE SET revision = excluded.revision,'
                    ' fingerprint = excluded.fingerprint',
                    [(target_id, row['id'], row['revision'], row['fingerprint']) for row in self._db.execute(
                        'SELECT id, revision, fingerprint FROM items WHERE target_id = ?', (target_id,)).fetchall()
                     if row['id'] not in staying])
                self._db.execute('DELETE FROM items WHERE target_id = ?', (target_id,))
                for position, item in enumerate(items):
                    fingerprint = fingerprint_of(item)
                    before = known.get(item['id'])
                    revision = 1 if before is None else (
                        before['revision'] if before['fingerprint'] == fingerprint else before['revision'] + 1)
                    self._db.execute(
                        'INSERT INTO items (target_id, id, revision, fingerprint, status, body, position, updated_at)'
                        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                        (target_id, item['id'], revision, fingerprint, item['status'],
                         json.dumps(item, ensure_ascii=False), position, now),
                    )
                self._db.execute('UPDATE targets SET last_seen = ? WHERE id = ?', (now, target_id))
                self._db.execute('COMMIT')
            except BaseException:
                self._db.execute('ROLLBACK')
                raise

    def items_of(self, target_id: str) -> list[dict[str, Any]]:
        rows = self._all('SELECT revision, body FROM items WHERE target_id = ? ORDER BY position', (target_id,))
        return [{**json.loads(row['body']), 'revision': row['revision']} for row in rows]

    def item(self, target_id: str, item_id: str) -> dict[str, Any] | None:
        row = self._one('SELECT revision, body FROM items WHERE target_id = ? AND id = ?', (target_id, item_id))
        return None if row is None else {**json.loads(row['body']), 'revision': row['revision']}

    # -- responses ----------------------------------------------------------------

    def add_response(self, *, target_id: str, item_id: str, item_revision: int, key: Key, client: str,
                     action: str, body: dict[str, Any], as_correction: bool, sent_at: float | None,
                     state: str, conflict: str | None, reason: str | None, signed: str | None = None,
                     signature: str | None = None, signer: str | None = None, signer_key: str | None = None) -> str:
        response_id = uuid.uuid4().hex
        self._run(
            'INSERT INTO responses (id, target_id, item_id, item_revision, person_id, key_id, client, action, body,'
            ' as_correction, sent_at, received_at, state, conflict, reason, signed, signature, signer, signer_key,'
            ' answered_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (response_id, target_id, item_id, item_revision, key.person_id, key.id, client, action,
             json.dumps(body, ensure_ascii=False), int(as_correction), sent_at, self.now(), state, conflict, reason,
             signed, signature, signer, signer_key, self._name_of(key.person_id)),
        )
        self.audit('response.add', person_id=key.person_id, key_id=key.id, target_id=target_id, item_id=item_id,
                   response_id=response_id, detail={'action': action, 'client': client, 'state': state,
                                                    'conflict': conflict})
        return response_id

    def response(self, response_id: str) -> dict[str, Any] | None:
        row = self._one('SELECT * FROM responses WHERE id = ?', (response_id,))
        return None if row is None else response_of(row)

    def open_response_for(self, target_id: str, item_id: str) -> dict[str, Any] | None:
        row = self._one(
            'SELECT * FROM responses WHERE target_id = ? AND item_id = ? AND state IN (?, ?) ORDER BY received_at',
            (target_id, item_id, *OPEN_STATES),
        )
        return None if row is None else response_of(row)

    def take_for_delivery(self, target_id: str, redeliver_after: float) -> list[dict[str, Any]]:
        """What waits for a target: every pending response, oldest first, and any
        delivered so long ago with no outcome that the target likely lost it.
        One the target said it holds (`waiting`) is not offered again on a
        timer: only when the target connects again (see connect_target)."""
        now = self.now()
        rows = self._all(
            'SELECT * FROM responses WHERE target_id = ? AND (state = ? OR'
            ' (state = ? AND waiting IS NULL AND delivered_at < ?)) ORDER BY received_at',
            (target_id, 'pending', 'delivered', now - redeliver_after),
        )
        if rows:
            self._run(
                f'UPDATE responses SET state = ?, delivered_at = ? WHERE id IN ({",".join("?" * len(rows))})',
                ('delivered', now, *[row['id'] for row in rows]),
            )
        return [response_of(row) for row in rows]

    def hold(self, response_id: str, waiting: str, reason: str | None, key: Key) -> None:
        """The target has the response but holds it until its person does
        something there, such as trusting the device that signed it. It stays
        open, and the person sees why."""
        self._run('UPDATE responses SET waiting = ?, reason = ? WHERE id = ? AND state IN (?, ?)',
                  (waiting, reason, response_id, *OPEN_STATES))
        row = self._one('SELECT person_id, target_id, item_id FROM responses WHERE id = ?', (response_id,))
        if row is not None:
            self.audit('response.held', person_id=row['person_id'], key_id=key.id, target_id=row['target_id'],
                       item_id=row['item_id'], response_id=response_id, detail={'waiting': waiting})

    def settle(self, response_id: str, state: str, *, outcome: str | None = None, reason: str | None = None,
               conflict: str | None = None, key: Key | None = None,
               only_from: tuple[str, ...] | None = None) -> bool:
        """Settles a response. With `only_from`, only if it is still in one of
        those states, in the same step, so two settlements racing (a session's
        outcome and the person withdrawing it) can't both win. Returns whether
        it settled."""
        guard = '' if only_from is None else f' AND state IN ({",".join("?" * len(only_from))})'
        changed = self._run('UPDATE responses SET state = ?, outcome = ?, reason = COALESCE(?, reason),'
                            ' conflict = COALESCE(?, conflict), waiting = NULL, settled_at = ? WHERE id = ?' + guard,
                            (state, outcome, reason, conflict, self.now(), response_id, *(only_from or ())))
        if changed.rowcount == 0:
            return False
        row = self._one('SELECT person_id, target_id, item_id FROM responses WHERE id = ?', (response_id,))
        if row is not None:
            self.audit(f'response.{state}', person_id=row['person_id'], key_id=None if key is None else key.id,
                       target_id=row['target_id'], item_id=row['item_id'], response_id=response_id,
                       detail={'outcome': outcome, 'reason': reason})
        return True

    def reopen(self, response_id: str, *, as_correction: bool, item_revision: int | None, key: Key) -> None:
        self._run('UPDATE responses SET state = ?, as_correction = ?, item_revision = COALESCE(?, item_revision),'
                  ' conflict = NULL, reason = NULL, waiting = NULL, delivered_at = NULL, settled_at = NULL WHERE id = ?',
                  ('pending', int(as_correction), item_revision, response_id))
        self.audit('response.resend', person_id=key.person_id, key_id=key.id, response_id=response_id)

    def set_signature(self, response_id: str, signed: str | None, signature: str | None, signer: str | None,
                      signer_key: str | None) -> None:
        """A resend's own signature, or none: a response sent on unsigned
        doesn't keep a signature over what it said before."""
        self._run('UPDATE responses SET signed = ?, signature = ?, signer = ?, signer_key = ? WHERE id = ?',
                  (signed, signature, signer, signer_key, response_id))

    def set_action(self, response_id: str, action: str) -> None:
        self._run('UPDATE responses SET action = ? WHERE id = ?', (action, response_id))

    def response_sender(self, response_id: str) -> int | None:
        row = self._one('SELECT person_id FROM responses WHERE id = ?', (response_id,))
        return None if row is None else int(row['person_id'])

    def to_review(self, person_id: int) -> list[dict[str, Any]]:
        """Responses held for review that are this person's to settle or to
        see: those to their own targets, from anyone, and those they sent."""
        rows = self._all('SELECT r.* FROM responses r JOIN targets t ON t.id = r.target_id WHERE r.state = ?'
                         ' AND (t.person_id = ? OR r.person_id = ?) ORDER BY r.received_at',
                         ('review', person_id, person_id))
        return [response_of(row) for row in rows]

    # -- retention ------------------------------------------------------------------

    def set_retention(self, person_id: int, root: str, days: int) -> None:
        self._run('INSERT INTO projects (person_id, root, retention_days) VALUES (?, ?, ?)'
                  ' ON CONFLICT (person_id, root) DO UPDATE SET retention_days = excluded.retention_days',
                  (person_id, root, days))
        self.audit('project.retention', person_id=person_id, detail={'root': root, 'days': days})

    def retention_for(self, person_id: int, root: str) -> int:
        """How long a project keeps what is settled: its own setting (its root
        matched as same_project does), else the longest default of the
        person's teams (keeping too much can be undone; losing can't), else
        the server's."""
        for row in self._all('SELECT root, retention_days FROM projects WHERE person_id = ?', (person_id,)):
            if same_project(row['root'], root):
                return int(row['retention_days'])
        row = self._one('SELECT MAX(t.retention_days) AS days FROM teams t JOIN team_members m ON m.team_id = t.id'
                        ' WHERE m.person_id = ?', (person_id,))
        return int(row['days']) if row is not None and row['days'] is not None else DEFAULT_RETENTION_DAYS

    def purge(self) -> int:
        """Deletes what is older than its project keeps: settled responses, and
        targets that ended, with their items. A target not heard from for
        VANISHED_AFTER has ended too, when it was last seen: a session that
        crashed never says so. Returns how many rows went."""
        now = self.now()
        removed = 0
        self._run('UPDATE targets SET ended_at = last_seen WHERE ended_at IS NULL AND last_seen < ?',
                  (now - VANISHED_AFTER,))
        for target in self._all('SELECT id, person_id, root, repo_root, project, ended_at FROM targets'):
            days = self.retention_for(target['person_id'], project_of(target))
            cutoff = now - days * 86400
            removed += self._run(
                'DELETE FROM responses WHERE target_id = ? AND settled_at IS NOT NULL AND settled_at < ?',
                (target['id'], cutoff)).rowcount
            if target['ended_at'] is not None and target['ended_at'] < cutoff:
                open_left = self._one('SELECT 1 FROM responses WHERE target_id = ? AND state IN (?, ?, ?)',
                                      (target['id'], 'pending', 'delivered', 'review'))
                if open_left is None:
                    removed += self._run('DELETE FROM targets WHERE id = ?', (target['id'],)).rowcount
        for table in ('decision_deliveries', 'push_notified'):
            removed += self._run(f'DELETE FROM {table} WHERE target_id NOT IN (SELECT id FROM targets)').rowcount
        removed += self._run('DELETE FROM audit WHERE at < ?', (now - self._longest_retention() * 86400,)).rowcount
        removed += self._run('DELETE FROM device_codes WHERE expires_at < ?', (now - 86400,)).rowcount
        return removed

    def _longest_retention(self) -> int:
        row = self._one('SELECT MAX(days) AS days FROM (SELECT MAX(retention_days) AS days FROM projects'
                        ' UNION ALL SELECT MAX(retention_days) FROM teams)')
        days = None if row is None else row['days']
        return max(DEFAULT_RETENTION_DAYS, int(days or 0))


def response_of(row: sqlite3.Row) -> dict[str, Any]:
    return {
        'id': row['id'],
        'target': row['target_id'],
        'item': row['item_id'],
        'itemRevision': row['item_revision'],
        'client': row['client'],
        'action': row['action'],
        'body': json.loads(row['body']),
        'asCorrection': bool(row['as_correction']),
        'sentAt': row['sent_at'],
        'receivedAt': row['received_at'],
        'state': row['state'],
        'conflict': row['conflict'],
        'reason': row['reason'],
        'outcome': row['outcome'],
        'settledAt': row['settled_at'],
        'signed': row['signed'] if 'signed' in row.keys() else None,
        'signature': ({'key': row['signer'], 'value': row['signature']}
                      if 'signature' in row.keys() and row['signature'] else None),
        'signerKey': row['signer_key'] if 'signer_key' in row.keys() else None,
        'person': row['answered_by'] if 'answered_by' in row.keys() else None,
        'waiting': row['waiting'] if 'waiting' in row.keys() else None,
    }
