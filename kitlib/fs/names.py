"""kitlib.fs.names: the names a file or folder the kit makes or serves may take.

  DEVICES                  con, prn, aux, nul, conin$, conout$, com0-com9, lpt0-lpt9 and com/lpt
                           with the superscript digits 1-3
  device_name(segment)     whether one path segment names a device on Windows
  plain_name(segment)      whether one path segment is plain (PLAIN, below)
  plain_path(path)         whether a /-path of at most MAX_PATH characters is plain names only
  MAX_NAME, MAX_PATH       128 characters a segment, 512 a path

Windows opens the device for such a name with any extension (`con.txt` is the console), so the
test is the segment's stem before its first dot, without trailing spaces (Windows drops them),
lower-cased. The one list of the kit: every check of a name that becomes a file uses it.

A plain name is letters, digits and `_ . + -`, starting with a letter, digit or `_`, at most
MAX_NAME characters, with no `..` anywhere in it, no trailing dot, and no device name. So a plain
name holds no separator, drive, stream (`:`), wildcard, space, percent sign or control
character, and Windows cannot read it as another name (a trailing dot or space is dropped
there). `+` is a literal character in a URL path (only a query reads it as a space). A plain
path is plain names joined by `/`: no empty part, so no leading, trailing or doubled `/`.
Every name the hub serves from a folder (httpd.static_file) and every path in a demo artifact
(kitlib.demosite) is held to this one rule. Nothing here touches the disk (kitlib.fs.below
finds the file a plain path names).
"""
import re

DEVICES = frozenset(['con', 'prn', 'aux', 'nul', 'conin$', 'conout$']
                    + ['%s%s' % (p, d) for p in ('com', 'lpt')
                       for d in '0123456789\u00b9\u00b2\u00b3'])
MAX_NAME = 128
MAX_PATH = 512
PLAIN = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.+-]{0,%d}' % (MAX_NAME - 1))


def device_name(segment):
    """True when the path segment `segment` (one name, no separator) is a Windows device name,
    with or without an extension."""
    return segment.split('.')[0].rstrip(' ').lower() in DEVICES


def plain_name(segment):
    """True when `segment` is a str that is one plain name (module docstring)."""
    return (type(segment) is str and PLAIN.fullmatch(segment) is not None
            and '..' not in segment and not segment.endswith('.')
            and not device_name(segment))


def plain_path(path):
    """True when `path` is a str of at most MAX_PATH characters whose every /-part is a plain
    name (module docstring)."""
    return (type(path) is str and 0 < len(path) <= MAX_PATH
            and all(plain_name(part) for part in path.split('/')))
