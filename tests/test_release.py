"""What a release promises: one version number everywhere it is written, and a
ready-made compose file that runs what the repository's own does."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from eponine.app import VERSION

ROOT = Path(__file__).resolve().parents[1]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding='utf-8')


def test_the_version_is_the_same_wherever_it_is_written() -> None:
    version = tomllib.loads(read('pyproject.toml'))['project']['version']
    assert VERSION == version, 'run `uv sync` after changing it'
    newest = re.search(r'^## (\S+) \(\d{4}-\d\d-\d\d\)$', read('CHANGELOG.md'), re.MULTILINE)
    assert newest is not None and newest[1] == version, 'the changelog starts with this version'
    image = re.search(r'image: ghcr\.io/bbuehne/eponine:(\S+)', read('deploy/compose.yaml'))
    assert image is not None and image[1] == version.rpartition('.')[0]


def test_the_ready_made_compose_file_runs_what_the_repositorys_own_does() -> None:
    def lines(name: str) -> list[str]:
        kept = [line for line in read(name).splitlines() if line.strip() and not line.lstrip().startswith('#')]
        # Built here or fetched; and only the older one knows the names from before the rename.
        return [re.sub(r':-\$\{DOCKET_\w+:-\}\}', ':-}', line) for line in kept
                if not line.strip().startswith(('image:', 'build:'))]

    assert lines('deploy/compose.yaml') == lines('compose.yaml')
