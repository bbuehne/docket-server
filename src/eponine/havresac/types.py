"""Which files are taken, told by what is in them and not only by their name.

Nothing among the files can run a script in a browser: no HTML, no SVG, no XML.
The one exception is a tool's own page about a bundle's files (`PAGE`): taken
only where there is an address for such pages, and served only there.
"""

from __future__ import annotations

#: Each family's file endings, and the type each is served as.
FAMILIES: dict[str, dict[str, str]] = {
    'audio': {'mp3': 'audio/mpeg', 'm4a': 'audio/mp4', 'm4b': 'audio/mp4', 'wav': 'audio/wav', 'ogg': 'audio/ogg',
              'opus': 'audio/ogg', 'flac': 'audio/flac'},
    'picture': {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'gif': 'image/gif', 'webp': 'image/webp'},
    'pdf': {'pdf': 'application/pdf'},
    'video': {'mp4': 'video/mp4', 'm4v': 'video/mp4', 'webm': 'video/webm', 'mov': 'video/quicktime'},
    'text': {'txt': 'text/plain', 'log': 'text/plain'},
}
#: A page a tool made to show a bundle's files in, and the largest one taken.
PAGE = 'text/html'
PAGE_BYTES = 5 * 1024 * 1024
#: How much of a file `looks_like` needs to see.
HEAD = 64


def endings(families: list[str]) -> dict[str, str]:
    return {ending: kind for family in families for ending, kind in FAMILIES[family].items()}


def looks_like(kind: str, head: bytes) -> bool:
    """Whether a file's first bytes are those of the type it is said to be."""
    match kind:
        case 'audio/mpeg':
            return head[:3] == b'ID3' or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
        case 'audio/wav':
            return head[:4] in (b'RIFF', b'RF64') and head[8:12] == b'WAVE'
        case 'audio/ogg':
            return head[:4] == b'OggS'
        case 'audio/flac':
            return head[:4] == b'fLaC'
        case 'audio/mp4' | 'video/mp4':
            return head[4:8] == b'ftyp'
        case 'video/quicktime':
            return head[4:8] in (b'ftyp', b'moov', b'mdat', b'wide', b'free', b'skip')
        case 'video/webm':
            return head[:4] == b'\x1a\x45\xdf\xa3'
        case 'image/png':
            return head[:8] == b'\x89PNG\r\n\x1a\n'
        case 'image/jpeg':
            return head[:3] == b'\xff\xd8\xff'
        case 'image/gif':
            return head[:6] in (b'GIF87a', b'GIF89a')
        case 'image/webp':
            return head[:4] == b'RIFF' and head[8:12] == b'WEBP'
        case 'text/html':
            return head.lstrip()[:14].lower() == b'<!doctype html'
        case 'text/plain':
            # Nothing marks a text: it is one if nothing in it can't be in one.
            # Windows writes some as UTF-16, which begins by saying so. What it
            # says doesn't matter: a browser is told to show it as text.
            return head[:2] in (b'\xff\xfe', b'\xfe\xff') or not any(one < 32 and one not in b'\t\n\r\f\x08\x1b' for one in head)
        case 'application/pdf':
            return head[:5] == b'%PDF-'
    return False
