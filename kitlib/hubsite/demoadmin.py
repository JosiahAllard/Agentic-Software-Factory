"""kitlib.hubsite.demoadmin: the demo artifact store's admin routes, for the local listener only.

  routes(store) -> {(method, path): route}
        GET and HEAD VERSIONS_PATH, and POST VERSIONS_PATH (an httpd.RawRoute), over `store`
        (a kitlib.demosite.artifacts.Store). kitlib.hubsite.serve adds them to the local
        listener alone, and only when the demo listener serves a store: the tunnel and demo
        listeners never have them, so there they are the 404 of any unknown path.
  VERSIONS_PATH                 /api/v1/demo/versions
  UPLOAD_TYPE                   application/octet-stream (kitlib.hubclient.localask's)
  META_MAX                      bytes of the upload's first line (localask's)

GET (or HEAD) VERSIONS_PATH, the owner or an agent: 200 {ok, projects: [{project, repo,
versions: [manifest, ...]}]}, the store's enabled versions newest first (Store.projects). No role
is 403 `forbidden`, field `role`.

POST VERSIONS_PATH, the owner or an agent, Content-Type UPLOAD_TYPE (httpd's 415 for any other,
JSON too) and at most the store's max_file plus META_MAX bytes (httpd's 413). The body is one
line of JSON, {project, version, kind, filename, sha256, changes, repo, entry} (entry for a site
alone; a key more or less is refused), ending in a newline, then exactly the payload: its size
is the Content-Length less that line. The role is checked before any byte of the body is read:
no role is 403 `forbidden`, field `role`, and httpd reads the rest away after the answer, for at
most its LINGER_S and LINGER_BYTES. Every refusal after that reads the whole body away first
(request.stream.discard), so a large upload gets its answer and not a reset. The answers:
  200 {ok, manifest}            published (Store.publish)
  400 `invalid`                 a bad first line (field `meta`), a body shorter than its length
                                (field `body`), or a PublishRefused, with its field (size,
                                sha256, kind, ...)
  409 `conflict`                VersionExists: the version, or one equal to it case-blind, is
                                published already (field `version`)
  429 `busy`                    TooMany, the day bound (field `version`), with Retry-After its
                                seconds
  503 `store`                   every PublishRefused of field `store`, whatever its cause: the
                                store's lock is held past its wait, or the disk refused the
                                staging or the placing. One status for all, field `store`, and a
                                fixed message: the store's own words name its folder. A client
                                that stalls past httpd's SOCKET_TIMEOUT_S is none of these: its
                                body reads short, so it is the 400 `body` above.
  503 `store`, CLOSING          the listener's door closed mid-upload (httpd.StreamClosed)
"""
import json

from kitlib.demosite import artifacts
from kitlib.hubclient.localask import META_MAX, UPLOAD_TYPE
from kitlib.hubclient.token import AGENT, OWNER
from kitlib.hubvalidate import BASE

from . import httpd

VERSIONS_PATH = BASE + '/demo/versions'
META_KEYS = ('project', 'version', 'kind', 'filename', 'sha256', 'changes', 'repo')
STORE_SAYS = 'the demo artifact store cannot take this upload now: its lock is held or its disk ' \
             'refused; ask again in a moment'
CALLERS = (OWNER, AGENT)


def _no_role():
    return httpd.refusal(403, 'forbidden', 'the demo versions are the owner\'s and an agent\'s',
                         'role')


def _meta(line):
    """The checked first line's dict, or None."""
    if len(line) > META_MAX or not line.endswith(b'\n'):
        return None
    try:
        meta = json.loads(line.decode('utf-8'))
    except (ValueError, RecursionError):
        return None
    if type(meta) is not dict:
        return None
    keys = set(meta)
    if not set(META_KEYS) <= keys or not keys <= set(META_KEYS + ('entry',)):
        return None
    return meta


def _refused(stream, status, code, message, field, headers=()):
    stream.discard()
    return httpd.refusal(status, code, message, field, headers)


def routes(store):
    """The admin routes over `store` (module docstring)."""

    def versions(request):
        if request.role not in CALLERS:
            return _no_role()
        return httpd.json_response(200, {'ok': True, 'projects': [
            {'project': project, 'repo': repo, 'versions': ms}
            for project, repo, ms in store.projects()]})

    def publish(request):
        if request.role not in CALLERS:
            return _no_role()
        stream = request.stream
        meta = _meta(stream.readline(META_MAX + 1))
        if meta is None:
            return _refused(stream, 400, 'invalid', 'the body must start with one line of JSON, '
                            'at most %d bytes: {%s, entry}' % (META_MAX, ', '.join(META_KEYS)),
                            'meta')
        try:
            manifest = store.publish(
                meta['project'], meta['version'], meta['kind'], meta['filename'], stream,
                stream.left, meta['sha256'], meta['changes'], meta['repo'], meta.get('entry'))
        except artifacts.PublishRefused as e:
            if stream.short:
                return _refused(stream, 400, 'invalid',
                                'the body is shorter than its Content-Length', 'body')
            if isinstance(e, artifacts.TooMany):
                return _refused(stream, 429, httpd.BUSY, e.message, e.field,
                                (('Retry-After', str(e.retry_after)),))
            if isinstance(e, artifacts.VersionExists):
                return _refused(stream, 409, 'conflict', e.message, e.field)
            if e.field == 'store':
                return _refused(stream, 503, 'store', STORE_SAYS, 'store')
            return _refused(stream, 400, 'invalid', e.message, e.field)
        return httpd.json_response(200, {'ok': True, 'manifest': manifest})

    return {('GET', VERSIONS_PATH): versions, ('HEAD', VERSIONS_PATH): versions,
            ('POST', VERSIONS_PATH): httpd.RawRoute(publish, UPLOAD_TYPE,
                                                    store.limits.max_file + META_MAX)}
