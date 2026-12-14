"""kitlib.hubvalidate.attachcheck: what a hub attachment may be (docs/hub-records.md
"Attachments"). The client checks a file with these rules before it uploads it, and the hub
checks them again on the upload and on the item that names it.

  KINDS              {extension: kind}: image (png jpg jpeg gif webp), pdf, and text (txt md log
                     json csv diff patch yaml yml); SVG and every other type are refused, as an
                     SVG can carry script
  CAPS               {kind: the largest file, in bytes}: 8 MiB an image or a PDF, 1 MiB a text
  MAX_BYTES          the largest cap: the upload route's body limit
  MAX_ITEM           attachments on one question, to-do or approval
  TYPES              {blob extension: the Content-Type the hub serves it as}
  BLOB_ID            a stored blob's name, `<sha256>.<blob extension>`
  kind(name)         a file name's kind, or None when its type is not taken
  blob_ext(name)     the extension its blob is stored under (jpeg is jpg, every text is txt)
  name_error(name)   why a file name cannot name an attachment, or None
  size_error(name, size)   why a file of `size` bytes is refused for its kind, or None
  sniff(ext, data)   whether `data` is a file of blob extension `ext`: an image's or a PDF's
                     signature at its start (SNIFF_BYTES are enough), or for a text the whole
                     file, UTF-8 with no NUL
  local_paths(text)  the absolute paths in `text` that name a file of a kind taken: drive paths
                     (a drive letter, a colon, then a slash or a backslash) and rooted POSIX
                     paths; never a UNC path or one inside a URL

local_paths is a look at the text alone: it never opens or checks a path. A UNC path is left out
because checking it would open an SMB connection, which can send the machine's credentials and
stalls on a dead host; a path inside a URL is the URL's. Nothing here reads a file, prints or
exits.
"""
import re

_IMAGE, _PDF, _TEXT = 'image', 'pdf', 'text'
KINDS = dict([(e, _IMAGE) for e in ('png', 'jpg', 'jpeg', 'gif', 'webp')] + [('pdf', _PDF)]
             + [(e, _TEXT) for e in ('txt', 'md', 'log', 'json', 'csv', 'diff', 'patch', 'yaml',
                                     'yml')])
CAPS = {_IMAGE: 8 << 20, _PDF: 8 << 20, _TEXT: 1 << 20}
MAX_BYTES = max(CAPS.values())
MAX_ITEM = 8
MAX_NAME = 128
SNIFF_BYTES = 16
TYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'gif': 'image/gif', 'webp': 'image/webp',
         'pdf': 'application/pdf', 'txt': 'text/plain; charset=utf-8'}
BLOB_ID = re.compile(r'^[0-9a-f]{64}\.(png|jpg|gif|webp|pdf|txt)\Z')
_SIGNATURES = {'png': (b'\x89PNG\r\n\x1a\n',), 'jpg': (b'\xff\xd8\xff',),
               'gif': (b'GIF87a', b'GIF89a'), 'pdf': (b'%PDF-',)}
_DRIVE = re.compile(r'^[A-Za-z]:[\\/]')
_LEAD = '("\'`<[{'
_TRAIL = '.,;:!?)"\'`>]}'


def _ext(name):
    return name.rpartition('.')[2].lower() if '.' in name else ''


def kind(name):
    """The kind of file `name` names by its extension (image, pdf, text), or None."""
    return KINDS.get(_ext(name)) if isinstance(name, str) else None


def blob_ext(name):
    """The extension a file named `name` is stored under: jpeg is jpg, every text is txt, the
    rest as they are; None for a type not taken."""
    k = kind(name)
    if k is None:
        return None
    return 'txt' if k == _TEXT else 'jpg' if _ext(name) == 'jpeg' else _ext(name)


def name_error(name):
    """Why `name` cannot be an attachment's name, or None: a base name of 1 to MAX_NAME printable
    characters, with no separator or colon, not starting with a dot, of a type taken."""
    if not isinstance(name, str) or not name or len(name) > MAX_NAME or not name.isprintable():
        return 'an attachment\'s name is 1 to %d printable characters' % MAX_NAME
    if any(c in name for c in '/\\:') or name.startswith('.'):
        return 'an attachment\'s name is a base name: no folder, colon or leading dot'
    if kind(name) is None:
        return ('%s is not a type an attachment may be: an image (png, jpg, gif, webp), a pdf, or '
                'a text (%s)' % (ascii(name), ', '.join(e for e, k in KINDS.items() if k == _TEXT)))
    return None


def size_error(name, size):
    """Why a file `name` of `size` bytes is refused for its size, or None (name_error first)."""
    cap = CAPS[kind(name)]
    if size > cap:
        return '%s is %d bytes; a%s %s attachment is at most %d (%d MiB)' % (
            name, size, 'n' if kind(name) == _IMAGE else '', kind(name), cap, cap >> 20)
    if size <= 0:
        return '%s is empty' % name
    return None


def sniff(ext, data):
    """Whether `data` is a file of blob extension `ext` (module docstring)."""
    if ext == 'txt':
        if b'\x00' in data:
            return False
        try:
            data.decode('utf-8')
        except UnicodeDecodeError:
            return False
        return True
    if ext == 'webp':
        return data[:4] == b'RIFF' and data[8:12] == b'WEBP'
    return any(data.startswith(s) for s in _SIGNATURES.get(ext, ()))


def local_paths(text):
    """The absolute paths in `text`, in order and once each, that name a file of a kind taken:
    a token (split on white space) that starts with a drive (a letter, a colon, then a slash or
    a backslash) or with one `/`, with
    any quote or bracket around it and its closing punctuation dropped. A token that holds `://`
    (a URL) or starts with two separators (a UNC path) names none."""
    out = []
    for token in text.split() if isinstance(text, str) else ():
        path = token.lstrip(_LEAD).rstrip(_TRAIL)
        if '://' in path or path[:2] in ('\\\\', '//', '/\\', '\\/'):
            continue
        if not (_DRIVE.match(path) or (path.startswith('/') and len(path) > 1)):
            continue
        if kind(path.replace('\\', '/').rpartition('/')[2]) and path not in out:
            out.append(path)
    return out
