"""A file's digest, `sha256-4mib`: SHA-256 over the raw SHA-256 digests of its
4 MiB pieces, in order, the last piece as long as what is left. A file of one
piece follows the same rule, so this never equals the file's plain SHA-256.
Each piece can be checked as it arrives, and an upload taken up again without
reading the file afresh."""

from __future__ import annotations

import hashlib

METHOD = 'sha256-4mib'
PIECE = 4 * 1024 * 1024


def pieces_of(size: int) -> int:
    return (size + PIECE - 1) // PIECE


def piece_size(size: int, number: int) -> int:
    """How long piece `number` (from 0) of a file is."""
    return min(PIECE, size - number * PIECE)


def of_pieces(pieces: list[str]) -> str:
    return hashlib.sha256(b''.join(bytes.fromhex(one) for one in pieces)).hexdigest()


def of_bytes(data: bytes) -> tuple[str, list[str]]:
    """A file's digest and its pieces', for tests and small tools."""
    pieces = [hashlib.sha256(data[at:at + PIECE]).hexdigest() for at in range(0, len(data), PIECE)]
    return of_pieces(pieces), pieces
