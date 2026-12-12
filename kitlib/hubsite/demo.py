"""kitlib.hubsite.demo: the demo listener, the reviewers' door to the owner's demos.

  start(demo, store=None, log=None) -> httpd.Listener
        the demo listener on 127.0.0.1:demo.port (demo: kitlib.hubclient.settings.Demo), bound
        and not started, over the artifact store `store` (a kitlib.demosite.artifacts.Store, or
        None for none). httpd.BindRefused when the port cannot be bound.
  attach(lis, store)
        serve the store `store` on `lis`, bound by start and not yet started (serve opens the
        store only after the bind).
  HEALTH_PATH, PAGE_PATH        GET
  DOWNLOAD_PATH                 GET and HEAD, ?project=<name>&version=<name>
  VIA                           the source it records (it records nothing yet)

A door with no hub power (docs/modules/hub-design.md "Contract", "Three listeners"). It is never
given the hub's Api: httpd gives a listener with no Api no role, whatever its gate answers, and
answers every /api/ path that is not one of its own routes with a 404, so no hub route, the
pairing and stop routes among them, is reachable here. Its gate answers None for every request:
there is no reviewer login yet, so it lets everyone through to its own routes and to nothing
else. GET HEALTH_PATH answers {"ok": true} and nothing more (it may leave the machine). GET
PAGE_PATH lists the store's projects, each version newest first with its kind, size, date,
changes and a download link, every value HTML-escaped; with no store, or nothing published, it
is the fixed PAGE. GET or HEAD DOWNLOAD_PATH streams one version's payload as an attachment
named by its manifest (httpd "Streams"); a missing or unknown name, or a kind switched off, is
a 404. Every other path is a 404. It has no admin route: the demo's admin is the hub's own
routes on the owner's listeners; publishing is not a route here.

Credentials. A local browser sends the owner's hub session cookie (auth.cookie_name) to any
loopback port, and a request may carry an Authorization or a Cf-Access-* header. Nothing here
reads, logs or stores a Cookie, an Authorization or any Cf-Access-* header: the gate reads no
header, the routes read none, and the listener is made with via_header False, so httpd reads no
client header beyond what its own steps need (Host, Origin, Content-Type, Content-Length,
Accept-Encoding). httpd's access line holds no header and no query. The one value a request
sends that a route reads is DOWNLOAD_PATH's query, two names checked against the store's own
patterns before any file is named; what an answer shows comes from the store's manifests, never
from the request, so none can echo what a request sent.

Like the tunnel listener: no Host rule (the tunnel program hands on the public host name), and
a write needs an `https` Origin that names its Host.
"""
import html
import urllib.parse

from . import httpd

VIA = 'demo'
ORIGIN_SCHEME = 'https'         # a reviewer's browser reaches the demo's public name over https
HEALTH_PATH = '/health'
PAGE_PATH = '/'
DOWNLOAD_PATH = '/download'
DOWNLOAD_TYPE = 'application/octet-stream'
PAGE = (b'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        b'<meta name="viewport" content="width=device-width, initial-scale=1">'
        b'<title>Demo</title></head>\n<body><h1>Demo</h1><p>Not open yet.</p></body></html>\n')


def _no_login(request):
    """The gate: no role for anyone, and nothing of the request read."""
    return None


def _health(request):
    return httpd.json_response(200, {'ok': True})


def _size(n):
    for unit in ('bytes', 'KiB', 'MiB'):
        if n < 1024 or unit == 'MiB':
            return ('%d %s' % (n, unit)) if unit == 'bytes' else ('%.1f %s' % (n, unit))
        n /= 1024.0
    return ''


def _listing(projects):
    """The page of `projects` (Store.projects()), every value escaped."""
    e = lambda v: html.escape(str(v), quote=True)       # noqa: E731
    out = ['<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width, initial-scale=1">'
           '<title>Demo</title></head>\n<body><h1>Demo</h1>\n']
    for project, _repo, versions in projects:
        out.append('<section><h2>%s</h2>\n' % e(project))
        for m in versions:
            link = '%s?%s' % (DOWNLOAD_PATH, urllib.parse.urlencode(
                (('project', m['project']), ('version', m['version']))))
            out.append('<article><h3>%s</h3><p>%s, %s, %s</p><ul>%s</ul>'
                       '<p><a href="%s" download>%s</a></p></article>\n' % (
                           e(m['version']), e(m['kind']), e(_size(m['size'])),
                           e(m['created_at'][:10]),
                           ''.join('<li>%s</li>' % e(c) for c in m['changes']),
                           e(link), e(m['filename'])))
        out.append('</section>\n')
    out.append('</body></html>\n')
    return ''.join(out).encode('utf-8')


def _routes(store):
    def page(request):
        projects = store.projects() if store is not None else []
        body = _listing(projects) if projects else PAGE
        return httpd.Response(200, body, httpd.CONTENT_TYPES['.html'])

    def download(request):
        query = request.query or {}
        found = None
        if store is not None:
            found = store.open_payload(query.get('project'), query.get('version'))
        if found is None:
            return httpd.refusal(404, 'not_found', 'there is no such download')
        file, size, manifest = found
        return httpd.stream_response(file, size, DOWNLOAD_TYPE, (
            ('Content-Disposition', 'attachment; filename="%s"' % manifest['filename']),))

    return {('GET', HEALTH_PATH): _health, ('GET', PAGE_PATH): page,
            ('GET', DOWNLOAD_PATH): download, ('HEAD', DOWNLOAD_PATH): download}


def start(demo, store=None, log=None):
    """The demo listener for `demo` (a settings.Demo): an httpd.Listener on the loopback address
    at demo.port with no Api, bound and not started (module docstring), over the artifact store
    `store` or none. `log(level, text)` gets httpd's lines. httpd.BindRefused when the port
    cannot be bound."""
    return httpd.Listener((httpd.LOOPBACK, demo.port), None, _no_login, host_rule=None,
                          routes=_routes(store), via=VIA, via_header=False,
                          origin_scheme=ORIGIN_SCHEME, log=log)


def attach(lis, store):
    """Serve the artifact store `store` on `lis`, a demo listener from start that is bound and
    not yet started: serve opens the store only once the port is bound, so a demo that cannot
    listen never makes the store's folder."""
    lis.routes.update(_routes(store))
