"""The database's shape, and every change to it, in order.

A database says which of these it has had (SQLite's `user_version`), and is
given the rest, in turn, when it is opened. Each runs once, whole or not at all.
Before any runs on a database already in use, it is copied beside itself.

**To change the database, add to the end of MIGRATIONS.** Never change one
that has been released: databases that have had it won't have it again.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

from .callers import browser_name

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

#: Columns added after a table was first made, before changes were
#: numbered, with their definitions.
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


class DatabaseTooNew(Exception):
    """The database has had changes this version of Eponine doesn't know."""


class DatabaseNotWritable(Exception):
    """The database can be read at most: nothing sent to the server would be
    kept. Usually its file belongs to another user."""


def as_first_numbered(db: sqlite3.Connection) -> None:
    """Everything up to when changes were first numbered. A database from
    before then may have any part of it, so each part is made only if missing."""
    statement = ''
    for line in SCHEMA.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ''
    for table, columns in ADDED_COLUMNS.items():
        have = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
        for column, definition in columns.items():
            if column not in have:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS people_by_email ON people (email COLLATE NOCASE)')


def name_browser_keys_as_people_would(db: sqlite3.Connection) -> None:
    """Browser keys were once named "browser (how): <whole user-agent>"; now
    they're named as a person would say it ("Safari on Mac")."""
    for key_id, label in db.execute(
            "SELECT id, label FROM keys WHERE kind = 'client' AND label LIKE 'browser%: %'"
            " AND (label LIKE '%Mozilla/%' OR label LIKE '%: unknown browser')").fetchall():
        db.execute('UPDATE keys SET label = ? WHERE id = ?', (browser_name(label.split(': ', 1)[1]), key_id))


def add_issue_lists(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE issue_lists (
  person_id INTEGER NOT NULL REFERENCES people(id),
  project TEXT NOT NULL,
  name TEXT NOT NULL,
  as_of REAL NOT NULL,
  body TEXT NOT NULL,
  content TEXT NOT NULL,
  received_at REAL NOT NULL,
  PRIMARY KEY (person_id, project)
)""")


def add_demonstrations(db: sqlite3.Connection) -> None:
    """Stakeholder questions with files to look at and vote on, who opened
    each, and what its owner passed on before deciding."""
    db.execute('ALTER TABLE stakeholder_questions ADD COLUMN files TEXT')
    db.execute("ALTER TABLE stakeholder_answers ADD COLUMN votes TEXT NOT NULL DEFAULT '[]'")
    db.execute('ALTER TABLE project_settings ADD COLUMN show_new_pages INTEGER NOT NULL DEFAULT 0')
    db.execute("""CREATE TABLE stakeholder_opened (
  question_id INTEGER NOT NULL REFERENCES stakeholder_questions(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES people(id),
  opened_at REAL NOT NULL,
  PRIMARY KEY (question_id, person_id)
)""")
    db.execute("""CREATE TABLE passed_on (
  id INTEGER PRIMARY KEY,
  question_id INTEGER NOT NULL REFERENCES stakeholder_questions(id) ON DELETE CASCADE,
  answers TEXT NOT NULL,
  words TEXT NOT NULL,
  note TEXT NOT NULL,
  passed_at REAL NOT NULL
)""")
    db.execute("""CREATE TABLE passed_on_deliveries (
  target_id TEXT NOT NULL,
  passed_id INTEGER NOT NULL,
  offered_at REAL,
  seen_at REAL,
  PRIMARY KEY (target_id, passed_id)
)""")


def add_uploads(db: sqlite3.Connection) -> None:
    """Files that stakeholders send in, and who may; votes left for a session
    that ended, offered to its project's next; and what an answer was to."""
    db.execute('ALTER TABLE shares ADD COLUMN can_upload INTEGER NOT NULL DEFAULT 0')
    db.execute('ALTER TABLE stakeholder_questions ADD COLUMN wants_files INTEGER NOT NULL DEFAULT 0')
    db.execute("ALTER TABLE passed_on ADD COLUMN files TEXT NOT NULL DEFAULT '[]'")
    db.execute('ALTER TABLE responses ADD COLUMN title TEXT')
    db.execute('ALTER TABLE responses ADD COLUMN left_to TEXT')
    db.execute('ALTER TABLE responses ADD COLUMN left_at REAL')
    db.execute("""CREATE TABLE uploads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question_id INTEGER NOT NULL REFERENCES stakeholder_questions(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES people(id),
  bundle TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  type TEXT NOT NULL,
  size INTEGER NOT NULL,
  digest TEXT NOT NULL,
  added_at REAL NOT NULL,
  arrived_at REAL,
  removed_at REAL
)""")
    db.execute('CREATE INDEX uploads_of_question ON uploads (question_id)')


def add_decided(db: sqlite3.Connection) -> None:
    """Decisions a session says can still be changed. One it no longer sends
    keeps its row, without its words, so that its revision goes on from there."""
    db.execute("ALTER TABLE targets ADD COLUMN actions TEXT NOT NULL DEFAULT ''")
    db.execute('ALTER TABLE targets ADD COLUMN origin TEXT')
    db.execute("""CREATE TABLE decided (
  target_id TEXT NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
  id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  fingerprint TEXT NOT NULL,
  body TEXT,
  position INTEGER NOT NULL,
  PRIMARY KEY (target_id, id)
)""")


#: Each change, in order: a database's number is how many it has had.
MIGRATIONS: tuple[Callable[[sqlite3.Connection], None], ...] = (
    as_first_numbered,
    name_browser_keys_as_people_would,
    add_issue_lists,
    add_demonstrations,
    add_uploads,
    add_decided,
)


def version_of(db: sqlite3.Connection) -> int:
    return int(db.execute('PRAGMA user_version').fetchone()[0])


def migrate(db: sqlite3.Connection, path: Path | None = None) -> None:
    """Gives an open database the changes it hasn't had. `path` is its file,
    copied first when it holds anything. The connection manages its own
    transactions (isolation_level None)."""
    had = version_of(db)
    if had > len(MIGRATIONS):
        raise DatabaseTooNew(f'this database is at change {had}, and this version of Eponine knows {len(MIGRATIONS)}: '
                             'run the newer version, or go back to a copy from before')
    if had == len(MIGRATIONS):
        return
    if path is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name = 'people'").fetchone():
        copy_aside(db, path.with_name(f'{path.name}.before-change-{had + 1}'), had)
    for number in range(had + 1, len(MIGRATIONS) + 1):
        db.execute('BEGIN IMMEDIATE')
        try:
            # Looked at again now that nobody else can write: a command may
            # have opened the same database at the same moment.
            if version_of(db) < number:
                MIGRATIONS[number - 1](db)
                db.execute(f'PRAGMA user_version = {number}')
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise


def copy_aside(db: sqlite3.Connection, to: Path, had: int) -> None:
    """A whole copy, in place of any from an earlier upgrade that was gone back
    from: the database has been used since. Not if another program has made the
    changes meanwhile (so it is past `had`): the copy there is then the one
    from before."""
    part = to.with_name(f'{to.name}.part')
    part.unlink(missing_ok=True)
    try:
        os.close(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        copy = sqlite3.connect(part)
        try:
            db.backup(copy)
            is_from_before = version_of(copy) == had
        finally:
            copy.close()
        if is_from_before:
            part.replace(to)
    finally:
        part.unlink(missing_ok=True)
