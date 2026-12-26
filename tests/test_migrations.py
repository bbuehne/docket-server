"""Opening a database made by an earlier version: it gets every change it
hasn't had, keeps what it holds, and is copied first."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from eponine import main, migrations
from eponine.migrations import MIGRATIONS, version_of
from eponine.store import Store

FIRST = Path(__file__).parent / 'data' / 'first-database.sql'


def first_database(path: Path) -> Path:
    db = sqlite3.connect(path)
    db.executescript(FIRST.read_text(encoding='utf-8'))
    db.close()
    return path


def before_decided(db: sqlite3.Connection) -> None:
    """Takes back change 6, to stand for a database from before it."""
    db.execute('DROP TABLE decided')
    for column in ('actions', 'origin'):
        db.execute(f'ALTER TABLE targets DROP COLUMN {column}')


def before_uploads(db: sqlite3.Connection) -> None:
    """Takes back changes 6 and 5, to stand for a database from before them."""
    before_decided(db)
    db.execute('DROP TABLE uploads')
    for table, column in (('shares', 'can_upload'), ('stakeholder_questions', 'wants_files'), ('passed_on', 'files'),
                          ('responses', 'title'), ('responses', 'left_to'), ('responses', 'left_at')):
        db.execute(f'ALTER TABLE {table} DROP COLUMN {column}')


def before_demonstrations(db: sqlite3.Connection) -> None:
    """Takes back changes 6, 5 and 4, to stand for a database from before them."""
    before_uploads(db)
    for table in ('stakeholder_opened', 'passed_on', 'passed_on_deliveries'):
        db.execute(f'DROP TABLE {table}')
    db.execute('ALTER TABLE stakeholder_questions DROP COLUMN files')
    db.execute('ALTER TABLE stakeholder_answers DROP COLUMN votes')
    db.execute('ALTER TABLE project_settings DROP COLUMN show_new_pages')


def shape(path: Path) -> dict[str, set]:
    db = sqlite3.connect(path)
    try:
        made = {name: {(row[1], row[2], row[3], row[4], row[5]) for row in db.execute(f'PRAGMA table_info({name})')}
                for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        made['indexes'] = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        made['version'] = {version_of(db)}
        return made
    finally:
        db.close()


def test_the_first_database_becomes_like_a_new_one_and_keeps_what_it_holds(tmp_path: Path) -> None:
    old, new = first_database(tmp_path / 'old.sqlite3'), tmp_path / 'new.sqlite3'
    Store(new).close()
    store = Store(old)
    assert store.person_by_name('sam')['id'] == 1 and store.target('t1')['name'] == 'bookshelf'
    assert [row['label'] for row in store.keys_of(1)] == ['Safari on Mac', 'browser: the one in the hall'], \
        "a browser's own long name is shortened; a person's name for a key is kept"
    store.close()
    assert shape(old) == shape(new)
    assert shape(new)['version'] == {len(MIGRATIONS)}


def test_it_is_copied_as_it_was_before_any_change(tmp_path: Path) -> None:
    old = first_database(tmp_path / 'e.sqlite3')
    before = shape(old)
    Store(old).close()
    copy = tmp_path / 'e.sqlite3.before-change-1'
    assert shape(copy) == before
    # Opened again there is nothing to do, and nothing to copy; nor for a new one.
    Store(old).close()
    Store(tmp_path / 'fresh.sqlite3').close()
    assert sorted(one.name for one in tmp_path.glob('*before*')) == [copy.name]
    assert list(tmp_path.glob('*.part')) == []


def test_a_database_from_just_before_numbering_only_gets_its_number(tmp_path: Path) -> None:
    path = tmp_path / 'e.sqlite3'
    store = Store(path)
    store.add_person('sam')
    store.close()
    db = sqlite3.connect(path)
    before_demonstrations(db)
    db.execute('DROP TABLE issue_lists')  # Newer than numbering: it wasn't there yet.
    db.execute('PRAGMA user_version = 0')
    db.close()
    store = Store(path)
    assert store.person_by_name('sam') is not None
    store.close()
    assert shape(path)['version'] == {len(MIGRATIONS)}


def test_a_running_servers_database_gains_issue_lists_and_is_copied_first(tmp_path: Path) -> None:
    path = tmp_path / 'e.sqlite3'
    store = Store(path)
    store.add_person('sam')
    store.close()
    db = sqlite3.connect(path)
    before_demonstrations(db)
    db.execute('DROP TABLE issue_lists')
    db.execute('PRAGMA user_version = 2')
    db.close()
    store = Store(path)
    assert store.person_by_name('sam') is not None and store.issue_lists(1) == []
    store.close()
    assert 'issue_lists' not in shape(tmp_path / 'e.sqlite3.before-change-3')


def test_nobody_may_send_files_until_let_in_by_name(tmp_path: Path) -> None:
    path = tmp_path / 'e.sqlite3'
    store = Store(path)
    owner, dana = store.add_person('sam'), store.add_person('dana')
    store.add_share(owner, 'm', 'r', person_id=dana, stakeholder=True, can_upload=True)
    store.close()
    whole = shape(path)
    with closing(sqlite3.connect(path)) as db:
        before_uploads(db)
        db.execute('PRAGMA user_version = 4')
    store = Store(path)
    assert store.uploaders_of(owner, 'm', 'r') == set(), 'a stakeholder from before still is one, and no more'
    assert len(store.shares_given(owner)) == 1
    store.close()
    assert shape(path) == whole


def test_a_session_from_before_decisions_says_it_takes_nothing_more(tmp_path: Path) -> None:
    path = tmp_path / 'e.sqlite3'
    store = Store(path)
    key = store.add_key(store.add_person('sam'), 'desk', 'session', set(), 'dks_x')
    store._run("INSERT INTO targets (id, person_id, tool, session_id, name, cwd, root, machine, key_id, connected_at,"
               " last_seen) VALUES ('t1', 1, 'tool', 's', 'n', 'c', 'r', 'm', ?, 1, 1)", (key,))
    store.close()
    whole = shape(path)
    with closing(sqlite3.connect(path)) as db:
        before_decided(db)
        db.execute('PRAGMA user_version = 5')
    store = Store(path)
    target = store.target('t1')
    assert target['actions'] == '' and target['origin'] is None and store.decided_of('t1') == []
    store.close()
    assert shape(path) == whole


def test_a_change_that_fails_leaves_nothing_of_itself(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'e.sqlite3'
    Store(path).close()
    before = shape(path)

    def half(db: sqlite3.Connection) -> None:
        db.execute('CREATE TABLE half (id INTEGER)')
        db.execute('INSERT INTO nowhere VALUES (1)')

    monkeypatch.setattr(migrations, 'MIGRATIONS', (*MIGRATIONS, half))
    with pytest.raises(sqlite3.OperationalError):
        Store(path)
    assert shape(path) == before
    # Put right, it goes on from there.
    monkeypatch.setattr(migrations, 'MIGRATIONS', (*MIGRATIONS, lambda db: db.execute('CREATE TABLE whole (id INTEGER)')))
    Store(path).close()
    assert 'whole' in shape(path) and shape(path)['version'] == {len(MIGRATIONS) + 1}


def test_a_database_from_a_newer_version_is_left_alone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / 'e.sqlite3'
    Store(path).close()
    db = sqlite3.connect(path)
    db.execute(f'PRAGMA user_version = {len(MIGRATIONS) + 3}')
    db.close()
    before = path.read_bytes()
    for command in (['person', 'add', 'sam'], ['serve', '--port', '0']):
        assert main(['--db', str(path), *command]) == 1
        assert 'run the newer version' in capsys.readouterr().err
    assert path.read_bytes() == before


def test_upgrading_again_after_going_back_copies_what_is_there_now(tmp_path: Path) -> None:
    db = first_database(tmp_path / 'eponine.sqlite3')
    old = db.read_bytes()
    Store(db).close()
    aside = db.with_name(f'{db.name}.before-change-1')
    db.write_bytes(old)  # Gone back, by copying the old one into place, and used since.
    with closing(sqlite3.connect(db)) as raw:
        raw.execute("INSERT INTO people (name, created_at) VALUES ('since', 1)")
        raw.commit()
    Store(db).close()
    with closing(sqlite3.connect(aside)) as raw:
        assert raw.execute("SELECT 1 FROM people WHERE name = 'since'").fetchone()
        assert raw.execute('PRAGMA user_version').fetchone()[0] == 0
