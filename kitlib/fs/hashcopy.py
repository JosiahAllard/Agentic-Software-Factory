"""kitlib.fs.hashcopy: a stream of a stated size copied to a file while it is hashed.

  copy(stream, size, path)   (got, sha256 hex) after writing at most size + 1 bytes to `path`

The copy reads `stream` only with read(n) for 0 < n <= CHUNK, and asks for no more than
size + 1 bytes in all: never read(-1) nor read(), because a request body's read(-1) reads all
that is left at once (kitlib.hubsite.httpd `_Body`), and a body longer than it says would then
be held whole. The one byte past `size` is how a long stream shows. The file is flushed and
fsynced only when exactly `size` bytes came; judging `got` against `size` is the caller's.
"""
import hashlib
import os

CHUNK = 64 << 10              # one read of the stream


def copy(stream, size, path):
    """(bytes written, hex SHA-256 of them): `stream` copied to a new file at `path` until it
    ends or size + 1 bytes came, fsynced when exactly `size` came. OSError from the file, and
    any exception from `stream`, pass through; the file is left for the caller to remove."""
    digest = hashlib.sha256()
    got = 0
    with open(path, 'xb') as out:
        while got <= size:
            chunk = stream.read(min(CHUNK, size + 1 - got))
            if not chunk:
                break
            got += len(chunk)
            digest.update(chunk)
            out.write(chunk)
        if got == size:
            out.flush()
            os.fsync(out.fileno())
    return got, digest.hexdigest()
