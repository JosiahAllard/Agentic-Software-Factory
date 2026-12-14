"""kitlib.hubsite.attachments: the files a question, to-do or approval carries (docs/hub-records.md
"Attachments"), kept as blobs in the store's FOLDER and served by two routes.

  FOLDER                 `_attachments`, under the store root: one file `<sha256>.<ext>` a blob
                         (attachcheck.BLOB_ID), named by its content, so a file attached twice is
                         one blob; a `.gitignore` of `*` is written in it when absent
  PATH                   /api/v1/attachments
  ATTACH_LOCK            held over each step that keeps, names or removes a blob (below)
  MAX_AGE_S              a blob or temp file no document names is removed once older than this
  routes(api, upload)    {(method, path): route}: GET and HEAD PATH, and with `upload` POST PATH
                         (an httpd.RawRoute); kitlib.hubsite.serve gives the local listener both
                         and the tunnel listener the reads alone
  add(api, coll, doc, req, texts)
                         api.add of `doc`, its `attachments` ([{name, id}], when given) bound
                         first (bind), the two under ATTACH_LOCK; then the answer's warnings
                         gain one `local-file-unattached` per local file the (field, text) pairs
                         of `texts` name that no attachment of the same base name carries
  bind(api, given)       [{name, id, type, bytes}] of an item's [{name, id}]: HubError `invalid`,
                         field `attachments`, for a list of more than attachcheck.MAX_ITEM, an
                         entry of other keys, a bad name, an id that is no blob id or whose
                         extension is not the name's, and a blob the folder lacks
  release(api, entries)  after an item's delete: removes each of its blobs that no question,
                         to-do or approval still names and that is older than MAX_AGE_S; a
                         younger one is left to the sweep, so a blob an upload has just kept
                         for another item is never taken
  sweep(api)             removes each blob and temp file of FOLDER older than MAX_AGE_S that no
                         document names: an upload whose add never came, a write a crash cut
  Both run after the work they follow has committed (the delete, the upload kept), so neither
  raises: a store that cannot be read (HubError, a closed store) or a remove that fails leaves
  the file to the next sweep.

POST PATH?name=<file name>, the owner or an agent, Content-Type UPLOAD_TYPE (httpd's 415 for any
other) and at most attachcheck.MAX_BYTES (httpd's 413). The role is checked before any byte of
the body is read (403 `forbidden`, field `role`); every refusal after that reads the body away
first. The name must pass attachcheck.name_error (400 `invalid`, field `name`) and the length its
kind's cap (field `size`). The body is streamed through kitlib.fs.hashcopy into a temp file of
FOLDER, outside the lock; a body shorter than its length is 400 `invalid`, field `body`, and one
that is not its kind (attachcheck.sniff) field `type`. The kept step, under ATTACH_LOCK: the temp
file is placed as the blob (kitlib.fs.replace.place_new, so a blob is never written over), or,
the blob being there already, removed and the blob's time set to now (os.utime) so the sweep
leaves it. Then the sweep runs. 200 {ok, id, bytes, type}: type is the kind (image, pdf, text).
A disk that refuses is 503 `store`, STORE_SAYS, fixed; the temp file goes whatever happens.

GET (or HEAD) PATH?id=<blob id>, the owner or an agent: the blob, streamed, as TYPES of its
extension, with CSP (`default-src 'none'; sandbox`, so a blob opened alone runs nothing) and, for
a PDF, `Content-Disposition: attachment`, so a PDF is never shown in the hub's origin. No header
names a file: the page's link carries the name. No role is 403 `forbidden` (FORBIDDEN); an id
that is not a blob id and a blob that is not there are one 404 `not_found` (NOT_FOUND, field id).

These routes are not the Api's, so agent_words never rewords them: every refusal text here is
fixed and names no path. Nothing here prints or exits.
"""
import os
import secrets
import threading
import time

from kitlib import hubvalidate
from kitlib.fs import hashcopy
from kitlib.fs import replace as fsreplace
from kitlib.hubclient.localask import UPLOAD_TYPE
from kitlib.hubclient.token import AGENT, OWNER
from kitlib.hubvalidate import BASE, attachcheck

from .store import TMP_SUFFIX, HubError

FOLDER = '_attachments'
PATH = BASE + '/attachments'
ATTACH_LOCK = threading.Lock()
MAX_AGE_S = 24 * 3600
CALLERS = (OWNER, AGENT)
COLLECTIONS = ('questions', 'todos', 'approvals')
FIELD = 'attachments'
CODE = 'local-file-unattached'
CSP = ('Content-Security-Policy', "default-src 'none'; sandbox")
GITIGNORE = '.gitignore'
FORBIDDEN = 'an attachment is read with the owner\'s or an agent\'s token'
NOT_FOUND = 'there is no such attachment'
UPLOADER = 'an attachment is uploaded with the owner\'s or an agent\'s token'
STORE_SAYS = 'the hub cannot keep this attachment now: its disk refused; ask again in a moment'
SHORT = 'the body is shorter than its Content-Length'


def folder(api):
    return os.path.join(api.store.root, FOLDER)


def _made(api):
    """FOLDER, made with its `.gitignore` when absent. OSError when the disk refuses."""
    where = folder(api)
    os.makedirs(where, exist_ok=True)
    try:
        with open(os.path.join(where, GITIGNORE), 'x', encoding='utf-8', newline='\n') as f:
            f.write('*\n')
    except FileExistsError:
        pass
    return where


def _named(api):
    """The blob ids some question, to-do or approval names."""
    out = set()
    for coll in COLLECTIONS:
        for d in api.store.docs(coll).values():
            entries = d.get(FIELD) if isinstance(d, dict) else None
            for e in entries if isinstance(entries, list) else ():
                if isinstance(e, dict) and isinstance(e.get('id'), str):
                    out.add(e['id'])
    return out


def _stale(path):
    """Whether the file at path is older than MAX_AGE_S (False when it cannot be read)."""
    try:
        return time.time() - os.stat(path).st_mtime > MAX_AGE_S
    except OSError:
        return False


def _drop(where, names, named):
    """Remove each file of `names` in `where` that `named` lacks and is older than MAX_AGE_S, its
    age read again just before its remove. A remove that fails is left for the next sweep.
    Under ATTACH_LOCK."""
    old = [n for n in names if n not in named and _stale(os.path.join(where, n))]
    for n in old:
        path = os.path.join(where, n)
        if _stale(path):
            try:
                fsreplace.remove(path)
            except OSError:
                pass


def sweep(api):
    """See the module docstring. Under ATTACH_LOCK, taken here."""
    where = folder(api)
    with ATTACH_LOCK:
        try:
            names = [n for n in os.listdir(where)
                     if attachcheck.BLOB_ID.match(n) or n.endswith(TMP_SUFFIX)]
        except OSError:
            return
        try:
            named = _named(api)
        except HubError:
            return
        _drop(where, names, named)


def release(api, entries):
    """See the module docstring. Under ATTACH_LOCK, taken here."""
    ids = {e.get('id') for e in entries or () if isinstance(e, dict)}
    ids = [i for i in ids if isinstance(i, str) and attachcheck.BLOB_ID.match(i)]
    if not ids:
        return
    with ATTACH_LOCK:
        try:
            named = _named(api)
        except HubError:
            return
        _drop(folder(api), ids, named)


def _bad(message):
    return HubError('invalid', message, FIELD)


def bind(api, given):
    """See the module docstring. Under ATTACH_LOCK, held by the caller through the write."""
    if not isinstance(given, list) or len(given) > attachcheck.MAX_ITEM:
        raise _bad('attachments is a list of at most %d {name, id}' % attachcheck.MAX_ITEM)
    where, out = folder(api), []
    for g in given:
        if not (isinstance(g, dict) and set(g) == {'name', 'id'}
                and isinstance(g['id'], str)):
            raise _bad('each attachment is {name, id}: the file\'s name and the id its upload '
                       'answered')
        why = attachcheck.name_error(g['name'])
        if why:
            raise _bad(why)
        m = attachcheck.BLOB_ID.match(g['id'])
        if not m or m.group(1) != attachcheck.blob_ext(g['name']):
            raise _bad('%s is not the id of a %s upload' % (ascii(g['id']), ascii(g['name'])))
        try:
            size = os.stat(os.path.join(where, g['id'])).st_size
        except OSError:
            raise _bad('there is no attachment %s on this hub: upload it first' % g['id'])
        out.append({'name': g['name'], 'id': g['id'], 'type': attachcheck.kind(g['name']),
                    'bytes': size})
    return out


def _unattached(coll, doc_id, texts, entries):
    have = {e['name'] for e in entries}
    out, seen = [], set()
    for field, text in texts:
        for path in attachcheck.local_paths(text):
            base = path.replace('\\', '/').rpartition('/')[2]
            if base in have or path in seen or not os.path.isfile(path):
                continue
            seen.add(path)
            out.append({'level': hubvalidate.WARN, 'rel': '%s/%s' % (coll, doc_id),
                        'field': field, 'code': CODE,
                        'message': 'names %s, a file on this machine the owner cannot open '
                                   'remotely: attach it with --attach %s' % (path, path)})
    return out


def add(api, coll, doc, req, texts):
    """See the module docstring. The local files are looked for after the write, outside every
    lock, so a slow drive stalls only this request."""
    with ATTACH_LOCK:
        if FIELD in doc:
            doc[FIELD] = bind(api, doc[FIELD])
            if not doc[FIELD]:
                del doc[FIELD]
        out = api.add(coll, doc, req)
    out['warnings'].extend(_unattached(coll, out['id'], texts, doc.get(FIELD) or ()))
    return out


def _sniffed(path, ext):
    with open(path, 'rb') as f:
        data = f.read() if ext == 'txt' else f.read(attachcheck.SNIFF_BYTES)
    return attachcheck.sniff(ext, data)


def routes(api, upload):
    """The attachment routes (module docstring)."""
    # here: httpd imports the Api, which imports this module for add, bind and release
    from . import httpd

    def _refused(stream, status, code, message, field):
        stream.discard()
        return httpd.refusal(status, code, message, field)

    def read(request):
        if request.role not in CALLERS:
            return httpd.refusal(403, 'forbidden', FORBIDDEN, 'role')
        blob = (request.query or {}).get('id')
        m = attachcheck.BLOB_ID.match(blob) if isinstance(blob, str) else None
        if m is None:
            return httpd.refusal(404, 'not_found', NOT_FOUND, 'id')
        try:
            f = open(os.path.join(folder(api), blob), 'rb')
        except OSError:
            return httpd.refusal(404, 'not_found', NOT_FOUND, 'id')
        try:
            size = os.fstat(f.fileno()).st_size
        except OSError:
            f.close()
            return httpd.refusal(404, 'not_found', NOT_FOUND, 'id')
        headers = (CSP,) + ((('Content-Disposition', 'attachment'),)
                            if m.group(1) == 'pdf' else ())
        return httpd.stream_response(f, size, attachcheck.TYPES[m.group(1)], headers)

    def take(request):
        if request.role not in CALLERS:
            return httpd.refusal(403, 'forbidden', UPLOADER, 'role')
        stream = request.stream
        name = (request.query or {}).get('name')
        why = attachcheck.name_error(name)
        if why:
            return _refused(stream, 400, 'invalid', why, 'name')
        size = stream.left
        why = attachcheck.size_error(name, size)
        if why:
            return _refused(stream, 400, 'invalid', why, 'size')
        ext, tmp = attachcheck.blob_ext(name), None
        try:
            try:
                where = _made(api)
                tmp = os.path.join(where, 'upload-%s%s' % (secrets.token_hex(8), TMP_SUFFIX))
                got, digest = hashcopy.copy(stream, size, tmp)
            except OSError:
                return _refused(stream, 503, 'store', STORE_SAYS, 'store')
            if got != size:
                return _refused(stream, 400, 'invalid', SHORT, 'body')
            try:
                fits = _sniffed(tmp, ext)
            except OSError:
                return _refused(stream, 503, 'store', STORE_SAYS, 'store')
            if not fits:
                return _refused(stream, 400, 'invalid', '%s is not a %s file' % (
                    ascii(name), 'UTF-8 text' if ext == 'txt' else ext), 'type')
            blob = '%s.%s' % (digest, ext)
            try:
                with ATTACH_LOCK:
                    path = os.path.join(where, blob)
                    if fsreplace.place_new(tmp, path):
                        tmp = None
                    else:
                        os.utime(path)
            except OSError:
                return _refused(stream, 503, 'store', STORE_SAYS, 'store')
        finally:
            if tmp is not None:
                try:
                    fsreplace.remove(tmp)
                except OSError:
                    pass
        sweep(api)
        return httpd.json_response(200, {'ok': True, 'id': blob, 'bytes': size,
                                         'type': attachcheck.kind(name)})

    out = {('GET', PATH): read, ('HEAD', PATH): read}
    if upload:
        out[('POST', PATH)] = httpd.RawRoute(take, UPLOAD_TYPE, attachcheck.MAX_BYTES)
    return out
