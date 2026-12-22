-- The database as the first public version made it, with a little in it.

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

INSERT INTO people (id, name, created_at) VALUES (1, 'sam', 1700000000);
INSERT INTO keys (id, person_id, label, kind, scopes, hash, created_at) VALUES
  (1, 1, 'browser (password): Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Safari/605.1.15', 'client', 'answer,see', 'h1', 1700000000),
  (2, 1, 'browser: the one in the hall', 'client', 'see', 'h2', 1700000000);
INSERT INTO targets (id, person_id, tool, session_id, name, cwd, root, machine, key_id, connected_at, last_seen) VALUES
  ('t1', 1, 'cc-docket', 's1', 'bookshelf', 'c', 'r', 'm', 1, 1700000000, 1700000000);
