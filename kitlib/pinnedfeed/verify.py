"""kitlib.pinnedfeed.verify: the named files of a sha256-pinned feed folder, checked before use.

  verify(folder, pin, files)   the sorted paths checked, or Refused naming the file

The pin is the sha256 of the bytes of `<folder>/SHA256SUMS` (the publisher's `kit_pin`, retribution
tools/java_feed.py), a file of `<64 lowercase hex>  <path>` lines, `/` paths relative to the folder
(a `*` may take the second space, as sha256sum's binary mode writes it); blank lines are skipped.
A reader names the files it will use: each must be listed and have the listed sha256. A listed file
nobody named is not read, and a folder holding more than SHA256SUMS lists is the publisher's check,
not this one. Names are plain paths (kitlib.fs.names) and resolve below the folder through
kitlib.fs.below, which follows links and refuses one that leaves the folder; the folder is trusted
to hold no hostile link, as the publisher is its only writer.
"""
import hashlib
import os
import re

from kitlib.fs import below, names

SUMS = 'SHA256SUMS'
PIN = re.compile(r'[0-9a-f]{64}\Z')
LINE = re.compile(r'([0-9a-f]{64}) [ *](\S.*)\Z')


class Refused(Exception):
    """The folder is not the pinned one, or a named file is not what it lists; the message says which."""


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _listed(sums):
    """{path: sha256} of the SHA256SUMS at `sums` (its pin already checked): Refused for a line that
    is not `<sha256>  <path>` or a path listed twice, compared casefolded."""
    listed, seen = {}, {}
    try:
        with open(sums, encoding='utf-8') as fh:
            lines = fh.read().splitlines()
    except UnicodeDecodeError:
        raise Refused('%s is not UTF-8 text' % sums)
    for line in lines:
        if not line.strip():
            continue
        m = LINE.match(line)
        if not m:
            raise Refused('%s holds a line that is not "<sha256>  <path>": %s' % (sums, line))
        digest, path = m.groups()
        if path.casefold() in seen:
            raise Refused('%s lists %s twice (as %s and %s)' % (sums, path, seen[path.casefold()], path))
        seen[path.casefold()] = path
        listed[path] = digest
    return listed


def verify(folder, pin, files):
    """The sorted `files` (plain `/` paths below `folder`) once SHA256SUMS has the sha256 `pin` and
    each file is listed there with its own sha256; Refused naming the file otherwise."""
    if not isinstance(pin, str) or not PIN.match(pin):
        raise Refused('the pin %r is not 64 lowercase hex' % (pin,))
    if not files:
        raise Refused('no file is named: nothing to verify')
    sums = os.path.join(folder, SUMS)
    if not os.path.isfile(sums):
        raise Refused('%s is missing: the folder is not the pinned feed' % sums)
    got = _sha256(sums)
    if got != pin:
        raise Refused('%s has the sha256 %s, not the pinned %s' % (sums, got, pin))
    listed = _listed(sums)
    for rel in sorted(set(files)):
        if not names.plain_path(rel):
            raise Refused('%r is not a plain path of / separated names' % (rel,))
        if rel not in listed:
            raise Refused('%s is not listed in %s, so it is not used' % (rel, sums))
        path = below.file_below(folder, rel)
        if path is None:
            raise Refused('%s is not a file below %s' % (rel, folder))
        have = _sha256(path)
        if have != listed[rel]:
            raise Refused('%s has the sha256 %s, not the %s %s states' % (path, have, listed[rel], sums))
    return sorted(set(files))
