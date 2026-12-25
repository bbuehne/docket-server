"""What Havresac takes. The text rules are Eponine's own: no control
characters, nothing that reorders text on screen, and no unknown fields."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from ..models import LINE_PATTERN, TEXT_PATTERN

#: The most files one bundle holds.
MAX_FILES = 20

Sha256 = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class FileIn(Strict):
    #: What people see it called: "Voice 1".
    label: Annotated[str, Field(pattern=LINE_PATTERN, min_length=1, max_length=200)]
    #: The file's own name, for saving it. Never a path here.
    name: Annotated[str, Field(pattern=LINE_PATTERN, max_length=200)] = ''
    type: Annotated[str, Field(pattern=r'^[a-z]+/[a-z0-9.+-]+$', max_length=100)]
    size: Annotated[int, Field(ge=1, le=2 ** 50)]
    digest: Sha256
    pieces: Annotated[list[Sha256], Field(min_length=1, max_length=25_000)]


class BundleIn(Strict):
    title: Annotated[str, Field(pattern=LINE_PATTERN, min_length=1, max_length=500)]
    note: Annotated[str, Field(pattern=TEXT_PATTERN, max_length=20_000)] = ''
    project: Annotated[str, Field(pattern=LINE_PATTERN, max_length=1024)] = ''
    #: An item points to it, or soon will: it goes some days after that is
    #: answered. Else it is shared by itself, and goes by its own age.
    attached: bool = False
    files: Annotated[list[FileIn], Field(min_length=1, max_length=MAX_FILES)]


class PiecesIn(Strict):
    """What a stakeholder's browser says of the file it is about to send: all
    else about it is in its ticket."""

    pieces: Annotated[list[Sha256], Field(min_length=1, max_length=25_000)]


class KeepIn(Strict):
    """What a bundle's owner wants for it. `keepDays`: at least so many days
    from now. `keepForGood`: until they remove it. `notice`: whether to tell
    them before it goes."""

    keepDays: Annotated[int, Field(ge=1, le=3650)] | None = None
    keepForGood: bool = False
    notice: bool | None = None


TemplateName = Annotated[str, Field(pattern=LINE_PATTERN, min_length=1, max_length=80)]
TemplateAbout = Annotated[str, Field(pattern=LINE_PATTERN, max_length=500)]
TemplateId = Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]


class TemplateIn(Strict):
    """From Eponine, on its owner's word: a page that came with a question is
    kept as a template, or as the new version of `template`."""

    owner: Annotated[int, Field(ge=1, le=2 ** 62)]
    bundle: Annotated[str, Field(pattern=r'^[a-z0-9]{26,64}$')]
    number: Annotated[int, Field(ge=0, lt=MAX_FILES)]
    digest: Sha256
    name: TemplateName = 'Template'
    about: TemplateAbout = ''
    template: TemplateId | None = None


class TemplateEditIn(Strict):
    """What its owner changes of a template; what is left out stays."""

    name: TemplateName | None = None
    about: TemplateAbout | None = None
    version: Annotated[int, Field(ge=1)] | None = None


class ToldIn(Strict):
    id: Annotated[str, Field(pattern=r'^[a-z0-9]{26,64}$')]
    goesAt: float | None = None
