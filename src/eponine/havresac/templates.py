"""Pages that tools made and their owner kept, to be used again.

A template is one person's, with a name and what it is for. It has versions:
one in use, and the ones before it, to go back to. Only its owner's word makes
one, or puts another version in use. The pages lie in a folder of their own,
`templates/<id>/<version>`, and stay until their owner deletes them.
"""

from __future__ import annotations

import os
import secrets
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from . import types
from .shelf import Refused, Shelf, gone_from_here

#: Versions kept of each, the one in use among them.
VERSIONS = 10
#: Templates one person may have.
MOST = 100


class Templates:
    def __init__(self, shelf: Shelf) -> None:
        self.shelf = shelf
        self.folder = shelf.folder / 'templates'

    def path(self, template: str, number: int) -> Path:
        assert template.isalnum()
        return self.folder / template / str(number)

    def of(self, owner: int) -> list[sqlite3.Row]:
        return self.shelf._all('SELECT t.*, v.size, v.digest, v.made_at AS version_at FROM templates t JOIN versions v'
                               ' ON v.template = t.id AND v.number = t.version WHERE t.owner = ? ORDER BY t.name', (owner,))

    def owned(self, template: str, owner: int) -> sqlite3.Row:
        row = next((one for one in self.of(owner) if one['id'] == template), None)
        if row is None:
            raise gone_from_here()
        return row

    def versions(self, template: str) -> list[sqlite3.Row]:
        """Newest first."""
        return self.shelf._all('SELECT * FROM versions WHERE template = ? ORDER BY number DESC', (template,))

    def page(self, template: str, owner: int, digest: str | None = None) -> Path:
        """The version in use, or the one with this digest: a question goes on
        showing the page it was asked with, after another took its place."""
        row = self.owned(template, owner)
        wanted = row['digest'] if digest is None else digest
        for one in self.versions(template):
            if one['digest'] == wanted and self.path(template, one['number']).is_file():
                return self.path(template, one['number'])
        raise gone_from_here()

    def keep(self, owner: int, bundle: str, number: int, digest: str, name: str, about: str,
             template: str | None = None) -> sqlite3.Row:
        """Keeps a page that came with a question: as a new template, or as
        the version now in use of one there is."""
        self.shelf.owned(bundle, owner)
        file = self.shelf.file(bundle, number)
        if file['type'] != types.PAGE or file['state'] != 'ready' or file['digest'] != digest:
            raise gone_from_here()
        with self.shelf._change() as db:
            now = self.shelf.now()
            if template is None:
                self._free_name(db, owner, name)
                if db.execute('SELECT COUNT(*) FROM templates WHERE owner = ?', (owner,)).fetchone()[0] >= MOST:
                    raise Refused(409, 'no_space', f'you have {MOST} templates, the most one person may have here')
                template, at = secrets.token_hex(16), 1
                db.execute('INSERT INTO templates (id, owner, name, about, made_at, version) VALUES (?, ?, ?, ?, ?, 1)',
                           (template, owner, name, about, now))
            else:
                if db.execute('SELECT 1 FROM templates WHERE id = ? AND owner = ?', (template, owner)).fetchone() is None:
                    raise Refused(404, 'not_found', 'that template is no longer here')
                known = db.execute('SELECT number FROM versions WHERE template = ? AND digest = ?', (template, digest)).fetchone()
                if known is not None:
                    db.execute('UPDATE templates SET version = ? WHERE id = ?', (known[0], template))
                    return self.owned(template, owner)
                at = db.execute('SELECT MAX(number) + 1 FROM versions WHERE template = ?', (template,)).fetchone()[0]
            # Its room is looked for as any file's is.
            self.shelf._room_for(db, owner, file['size'])
            place = self.path(template, at)
            place.parent.mkdir(parents=True, exist_ok=True)
            with open(self.shelf.path(bundle, number), 'rb') as there, open(place, 'wb') as here:
                shutil.copyfileobj(there, here)
                here.flush()
                os.fsync(here.fileno())
            db.execute('INSERT INTO versions (template, number, size, digest, made_at) VALUES (?, ?, ?, ?, ?)',
                       (template, at, file['size'], digest, now))
            db.execute('UPDATE templates SET version = ? WHERE id = ?', (at, template))
            old = [row[0] for row in db.execute('SELECT number FROM versions WHERE template = ? ORDER BY number DESC', (template,))]
            for number in old[VERSIONS:]:
                db.execute('DELETE FROM versions WHERE template = ? AND number = ?', (template, number))
                self.path(template, number).unlink(missing_ok=True)
        return self.owned(template, owner)

    def _free_name(self, db: sqlite3.Connection, owner: int, name: str, but: str = '') -> None:
        if any(row['name'].casefold() == name.casefold() and row['id'] != but
               for row in db.execute('SELECT id, name FROM templates WHERE owner = ?', (owner,))):
            raise Refused(409, 'name_taken', f'you have a template called {name} already')

    def change(self, template: str, owner: int, name: str | None, about: str | None, version: int | None) -> None:
        self.owned(template, owner)
        with self.shelf._change() as db:
            if name is not None:
                self._free_name(db, owner, name, template)
                db.execute('UPDATE templates SET name = ? WHERE id = ?', (name, template))
            if about is not None:
                db.execute('UPDATE templates SET about = ? WHERE id = ?', (about, template))
            if version is not None:
                if db.execute('SELECT 1 FROM versions WHERE template = ? AND number = ?', (template, version)).fetchone() is None:
                    raise gone_from_here()
                db.execute('UPDATE templates SET version = ? WHERE id = ?', (version, template))

    def remove(self, template: str, owner: int) -> None:
        self.owned(template, owner)
        with self.shelf._change() as db:
            db.execute('DELETE FROM templates WHERE id = ?', (template,))
        # Without its record nothing serves it: what can't be deleted now does no harm.
        shutil.rmtree(self.folder / template, ignore_errors=True)


def tool_view(row: sqlite3.Row) -> dict[str, Any]:
    return {'id': row['id'], 'name': row['name'], 'about': row['about'], 'size': row['size'], 'digest': row['digest'],
            'changedAt': row['version_at']}
