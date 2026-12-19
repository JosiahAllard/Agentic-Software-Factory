"""kitlib.hubsite.cli.common: what the tools/hub.py verbs share. TOOL is the tool's path,
START and OPEN its start and pairing commands; the hub client of a verb (hub), its printed
lines (put, show, listed, wrote) and the bodies it posts, with the files it attaches (attach).
"""
import json
import os

from kitlib import hubvalidate, kitroot
from kitlib.hubvalidate import attachcheck
from kitlib.hubclient import client, localask, scrub, settings
from kitlib.hubclient import errors as huberrors
from kitlib.hubclient import token as hubtoken
from kitlib.hubsite import selfrestart

ATTACH_ROUTE = '/attachments'      # kitlib.hubsite.attachments.PATH, below hubvalidate.BASE
TOOL = selfrestart.HUB_TOOL
START = '%s "%s" serve' % (kitroot.python(), TOOL)
OPEN = '%s "%s" open' % (kitroot.python(), TOOL)
# the refusals the tool prints as `REFUSED: <why>`, exit 1
REFUSED_ERRORS = (huberrors.ServeError, huberrors.TokenFileError)


def refused(out, port, status, obj):
    err = obj.get('error') if isinstance(obj.get('error'), dict) else {}
    out.line(scrub.scrub('REFUSED: the server on port %d answered %d %s: %s' % (
        port, status, err.get('code') or '', err.get('message') or 'not the expected answer')),
        err=True)
    return 1


def owner_token():
    folder = hubtoken.folder()
    token = hubtoken.read_token(folder, hubtoken.OWNER)
    if not token:
        raise huberrors.ServeError('no owner token in %s: run hub.py setup' % folder)
    return token


def put(out, text):
    """One line to stdout: `text` on one line, with no user or password of a URL, and with a
    character the console cannot show written as its escape (by `out.put`)."""
    out.put(scrub.scrub(' '.join(str(text).split())))


def show(a, out, obj, lines):
    """The answer `obj` of the server: as one JSON line with --json, else `lines`."""
    if getattr(a, 'json', False):
        out.line(scrub.scrub(json.dumps(obj, sort_keys=True)))  # ASCII; a `"` ends a URL's user
    else:
        for line in lines:
            put(out, line)
    return client.OK


def hub(a):
    return client.Client(getattr(a, 'port', None) or settings.load().port, ask=localask.ask)


def item(d, state=None, version=False):
    title = d.get('title') or d.get('text') or ''
    name = '%s v%s' % (d.get('id'), d.get('version')) if version else d.get('id')
    return '%s %s [%s] %s%s' % (name, state or d.get('status') or '-', d.get('repo') or '-', title,
                                done_note(d))


def done_note(d):
    """` (done by the hub: <why>)` after a question the hub marked done once its asker had the
    filed answer (done_by, docs/hub-questions.md "Done by the hub"), ` (done: <why>)` after one its
    asker marked done; nothing for any other document. The why on one line."""
    by, why = d.get('done_by'), d.get('done_why')
    why = ' '.join(why.split()) if isinstance(why, str) else ''
    if isinstance(by, str) and by.strip():
        who = 'the hub' if by in ('hub', 'hub-ended') else by.strip()
        return ' (done by %s%s)' % (who, ': ' + why if why else '')
    return ' (done: %s)' % why if why else ''


def listed(a, out, collection, version=False):
    """The lines of a collection. `version`: each line shows its document's version, for the
    collections that have a write which needs it named (--if-version)."""
    got = hub(a).get('/' + collection, query={'status': getattr(a, 'status', None),
                                             'repo': getattr(a, 'repo', None),
                                             'since': getattr(a, 'since', None)})
    return show(a, out, got, [item(d, version=version) for d in got.get('items') or []])


def wrote(a, out, got, line):
    """The answer of a write: its line, then one for each warning the store gave."""
    lines = [line]
    for w in got.get('warnings') or []:
        if isinstance(w, dict):
            lines.append(hubvalidate.format_line(hubvalidate.Finding(
                *[str(w.get(k) or '') for k in hubvalidate.Finding._fields])))
    return show(a, out, got, lines)


def attach(hub, paths, role):
    """The [{name, id}] of the files `paths` (--attach), uploaded as `role` (kitlib.hubsite
    .attachments), or None when there are none. Each is checked by its name, type and size
    (attachcheck) before any is sent: ServeError (REFUSED) for a file that cannot be attached."""
    if not paths:
        return None
    if len(paths) > attachcheck.MAX_ITEM:
        raise huberrors.ServeError('%d files to attach: an item takes at most %d'
                                   % (len(paths), attachcheck.MAX_ITEM))
    files = []
    for path in paths:
        name = os.path.basename(path)
        why = attachcheck.name_error(name)
        if why:
            raise huberrors.ServeError('cannot attach %s: %s' % (path, why))
        try:
            size = os.path.getsize(path) if os.path.isfile(path) else None
        except OSError as e:
            raise huberrors.ServeError('cannot read the attachment %s: %s' % (path, type(e).__name__))
        if size is None:
            raise huberrors.ServeError('cannot attach %s: it is not a file' % path)
        why = attachcheck.size_error(name, size)
        if why:
            raise huberrors.ServeError('cannot attach %s: %s' % (path, why))
        files.append((path, name, size))
    return [{'name': name, 'id': hub.upload(ATTACH_ROUTE, role, localask.UPLOAD_TYPE,
                                            client.file_chunks(path, size), size,
                                            query={'name': name}).get('id')}
            for path, name, size in files]


def text_of(path, what):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except (OSError, ValueError) as e:
        raise huberrors.ServeError('cannot read the %s file %s: %s' % (what, path, type(e).__name__))


def json_of(path, what):
    """The JSON value of a UTF-8 file (a BOM is skipped); the server judges its shape."""
    try:
        with open(path, encoding='utf-8-sig') as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise huberrors.ServeError('cannot read the %s file %s: %s' % (what, path, type(e).__name__))


def body(**fields):
    """The fields that were given: None, an empty list and a flag that is off are left out."""
    return {k: v for k, v in fields.items()            # 0 is a value: a place, a version
            if not (v is None or v is False or (isinstance(v, list) and not v))}


def one(collection, a):
    return '/%s/%s' % (collection, client.part(a.id))


def edits(a, body):
    """The body of a creator's edit or withdraw: its fields, --from and --if-version, and
    --urgent or --no-urgent when one was given (body leaves a False out)."""
    body.update({'from': a.who, 'if_version': a.if_version})
    if getattr(a, 'urgent', None) is not None:
        body['urgent'] = a.urgent
    return body
