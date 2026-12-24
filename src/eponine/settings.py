"""The server's settings from its environment.

Each is EPONINE_<NAME>. Before the server was named Eponine they were
DOCKET_..., and those names are still read when the new one isn't set, so a
deployment made before the rename keeps working.
"""

from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

#: The names a setting had before the rename, where it wasn't just DOCKET_<NAME>.
FORMER = {'DB': 'DOCKET_SERVER_DB', 'PORT': 'DOCKET_SERVER_PORT', 'BEHIND_PROXY': 'DOCKET_SERVER_BEHIND_PROXY'}


def env(name: str) -> str:
    """EPONINE_<name>, else its former name; '' when neither is set."""
    for variable in (f'EPONINE_{name}', FORMER.get(name, f'DOCKET_{name}')):
        value = os.environ.get(variable, '').strip()
        if value:
            return value
    return ''


def origin(value: str) -> str:
    """A server's address with nothing after the host, as a browser names it.
    Raises ValueError for anything else."""
    parts = urlsplit(value)
    if (parts.scheme not in ('http', 'https') or not re.fullmatch(r'[A-Za-z0-9.-]+(:\d+)?|\[[0-9a-fA-F:]+\](:\d+)?', parts.netloc)
            or parts.path not in ('', '/') or parts.query or parts.fragment):
        raise ValueError('is an address with nothing after the host, such as https://files.example.com')
    return f'{parts.scheme}://{parts.netloc.lower()}'


def env_name(name: str) -> str:
    """Which variable a setting came from, for a message about its value."""
    return next((variable for variable in (f'EPONINE_{name}', FORMER.get(name, f'DOCKET_{name}'))
                 if os.environ.get(variable, '').strip()), f'EPONINE_{name}')
