"""A notice in a Discord channel that a stakeholder question waits.

Link only, by the owner's rule: the notice says a question about a project
waits, mentions whom it is for, and links to it on the docket page. It carries
no word of the question, and nothing is ever read back from Discord: a
stakeholder answers on the page, signed in.

The server posts to a channel's webhook, which the project's owner gives it.
Only an address of Discord's own webhooks is taken, so the server can't be
aimed anywhere else.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

#: A Discord channel webhook: https://discord.com/api/webhooks/<id>/<token>
#: (also discordapp.com, and the ptb and canary hosts).
WEBHOOK = re.compile(r'^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d{5,30}/[A-Za-z0-9_-]{20,120}$')
#: A Discord user id, for a mention: a snowflake.
USER_ID = re.compile(r'^\d{15,22}$')


def is_webhook(url: str) -> bool:
    return bool(WEBHOOK.fullmatch(url.strip()))


def notice(project: str, owner: str, mentions: list[str], link: str) -> dict[str, Any]:
    """The message: who it's for, whose project, and the link. Mentions only
    ping the people named; nothing in it can ping anyone else."""
    who = ' '.join(f'<@{one}>' for one in mentions if USER_ID.fullmatch(one))
    text = f'A stakeholder question about **{_plain(project)}** from {_plain(owner)} waits for you: {link}'
    return {'content': f'{who} {text}'.strip()[:2000], 'allowed_mentions': {'parse': [], 'users': [
        one for one in mentions if USER_ID.fullmatch(one)][:100]}}


def _plain(text: str) -> str:
    """Text shown as itself: no markdown, no mention."""
    return re.sub(r'([\\*_~`|>\[\]()#@<:])', r'\\\1', text)[:100]


def _post(url: str, body: dict[str, Any]) -> int:
    import httpx2

    return httpx2.post(url, json=body, timeout=10).status_code


class DiscordNotices:
    """Posts notices. `post` sends one (URL, JSON body) and returns the status;
    replaceable in tests."""

    def __init__(self, post: Callable[[str, dict[str, Any]], int] | None = None) -> None:
        self.post = post or _post

    def send(self, webhook: str, project: str, owner: str, mentions: list[str], link: str) -> bool:
        if not is_webhook(webhook):
            return False
        try:
            status = self.post(webhook, notice(project, owner, mentions, link))
        except Exception as error:  # noqa: BLE001 - Discord's trouble must not reach anyone else
            log.warning('Discord notice: %s', type(error).__name__)
            return False
        if status >= 300:
            log.warning('Discord answered %s', status)
        return status < 300
