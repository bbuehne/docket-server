"""Havresac's settings, read once from its TOML file.

A line left out has the value here. A name that isn't known, or a value that
can't be right, stops the service from starting and says which: a limit someone
meant to set must never be quietly ignored.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator, ValidationError

from ..settings import origin

MIB = 1024 * 1024
GIB = 1024 * MIB

Family = Literal['audio', 'picture', 'pdf', 'video', 'text']
Days = Annotated[int, Field(ge=1, le=3650)]


class BadSettings(Exception):
    """The settings file can't be used, in words for whoever wrote it."""


Address = Annotated[str, AfterValidator(origin)]


class Part(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)


class ServerPart(Part):
    #: Where people's browsers reach Havresac.
    address: Address
    #: Where Havresac reaches Eponine.
    eponine: Address = 'http://127.0.0.1:7390'
    #: Where pages that tools made are shown from, if they are taken: another
    #: name for this same service, which then serves nothing but those pages.
    pages: Address | None = None

    @model_validator(mode='after')
    def _apart(self) -> ServerPart:
        if self.pages is not None and self.pages.partition('://')[2] == self.address.partition('://')[2]:
            raise ValueError('pages must be another address than address: a page there runs scripts a tool wrote')
        return self


class Sizes(Part):
    attached_file_mb: Annotated[int, Field(ge=1, le=100_000)] = 200
    total_per_person_gb: Annotated[int, Field(ge=1, le=100_000)] = 10
    #: What stakeholders send in: one file, and all of one person's in one
    #: project. It counts towards the 10 GB of the project's owner.
    uploaded_file_mb: Annotated[int, Field(ge=1, le=100_000)] = 50
    uploads_per_person_gb: Annotated[int, Field(ge=1, le=100_000)] = 1
    #: Never fill the disk past this: other programs need it too.
    leave_free_gb: Annotated[int, Field(ge=0, le=100_000)] = 5


class Keep(Part):
    after_answer_days: Days = 7
    unanswered_days: Days = 90
    shared_days: Days = 30
    unfinished_upload_hours: Annotated[int, Field(ge=1, le=720)] = 24
    notice_days: Days = 3
    longer_choices_days: Annotated[list[Days], Field(max_length=6)] = [30, 90]
    reminder_days: Days = 90


class Types(Part):
    attached: Annotated[list[Family], Field(min_length=1)] = ['audio', 'picture', 'pdf', 'video']
    uploaded: Annotated[list[Family], Field(min_length=1)] = ['audio', 'picture', 'pdf', 'video', 'text']


class Settings(Part):
    server: ServerPart
    sizes: Sizes = Sizes()
    keep: Keep = Keep()
    types: Types = Types()

    @property
    def file_bytes(self) -> int:
        return self.sizes.attached_file_mb * MIB

    @property
    def upload_bytes(self) -> int:
        return self.sizes.uploaded_file_mb * MIB

    @property
    def sender_bytes(self) -> int:
        return self.sizes.uploads_per_person_gb * GIB

    @property
    def person_bytes(self) -> int:
        return self.sizes.total_per_person_gb * GIB


def parse(text: str) -> Settings:
    try:
        return Settings.model_validate(tomllib.loads(text))
    except tomllib.TOMLDecodeError as error:
        raise BadSettings(f'it is not valid TOML: {error}') from None
    except ValidationError as error:
        raise BadSettings('; '.join(_said(one) for one in error.errors())) from None


def _said(one: object) -> str:
    assert isinstance(one, dict)
    where = '.'.join(str(part) for part in one['loc'])
    if one['type'] == 'extra_forbidden':
        return f'{where} is not a setting'
    if one['type'] == 'missing':
        return f'{where} is needed'
    return f"{where}: {one['msg']}"


def load(path: Path) -> Settings:
    try:
        return parse(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        raise BadSettings('there is no such file') from None
    except (OSError, UnicodeDecodeError) as error:
        raise BadSettings(f'it could not be read: {error}') from None
