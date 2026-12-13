"""kitlib.hubsite.view: the view listener, which serves a reviewer's site versions on their own
host.

  start(settings, gate, store, log=None) -> httpd.Listener
        the view listener on 127.0.0.1:settings.demo.view.port (settings: kitlib.hubclient.
        settings Settings whose demo.view is set; gate: the demo listener's own DemoGate; store:
        a kitlib.demosite.artifacts.Store), bound and not started. httpd.BindRefused when the
        port cannot be bound.
  headers(view_host, project, version, site) -> ((name, value), ...)
        the fixed headers of a site's answer: CSP, COOP, and COEP when `site` is isolated
  csp(view_host, project, version, connect=()) -> str
        the fixed Content-Security-Policy of one site version
  TYPES                         {extension: content type}: the only files it serves
  NOT_FOUND                     the one 404's message

A door with no hub power (docs/modules/hub-design.md "Contract", "Four listeners"). Like the demo
listener it is never given the hub's Api, so it gives no hub role and every /api/ path is a 404;
it has no route at all. Its gate is the demo listener's own DemoGate object, which serve hands
over: one key cache, one roster read, one audience, so the view hostname sits in the demo's own
Access application and a reviewer passes here as there (request.reviewer is set). A refusal is
logged on DemoGate's line, under its once-a-minute limit.

The host rule: the Host header, its port dropped, equals settings.demo.view.host (case-blind),
else 403. So the view port never answers under the portal's name, and the portal's port never
serves a site.

What it serves (the listener's fallback, httpd "fallback"): a GET or HEAD of
/s/<project>/<version>/<rest> (demo.SITES). In order:
  1. A request that sends a Service-Worker header, any value any number of times, is the 404:
     every browser sends one when it fetches a service worker's script, so no site registers a
     worker of its own (which could answer a navigation under its folder with a page that has
     no CSP). worker-src V is the second lock on that registration.
  2. demo.visible(request, project): a project not on the reviewer's roster row is the 404, and
     the store is never asked, so no file of it is named.
  3. The content type from <rest>'s extension (TYPES); any other extension is the 404, nothing
     is served under a guessed type.
  4. store.open_site_file(project, version, rest): an enabled site version's file under its
     site/ folder, by a plain path (kitlib.fs.names), never percent-decoded; anything else is
     the 404.
  5. A 200 that streams the file (httpd "Streams") with headers().
Any other path, and every refusal above, is the one 404 an unknown name gets (NOT_FOUND, field
path), so a reviewer cannot tell another's project from none.

The fixed headers. With V = https://<view host>/s/<project>/<version>/, a path-limited source
(project and version are the store's plain names: no `;`, `,`, quote or space):
  default-src V; script-src V 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' blob:;
  style-src V 'unsafe-inline'; img-src V data: blob:; media-src V data: blob:; font-src V data:;
  connect-src V blob: <allowed>; worker-src V blob:; frame-src 'none'; object-src 'none';
  base-uri 'self'; form-action V; frame-ancestors 'none'
V and never 'self': the view host also answers Cloudflare Access's own /cdn-cgi/ paths, one of
which gives a same-origin fetch the reviewer's identity, so no fetch, script, worker or form of
a site may name them, nor another project's or version's files. The allowed origins are the
owner's hub.demo.view.sites entry for the version (settings.Site.connect, each one https
origin the settings' pattern checked), in connect-src only. Every answer also sends COOP
same-origin, and COEP require-corp when the entry's `isolated` is set (a threaded build). With
httpd's SECURITY_HEADERS (nosniff, no-store, X-Frame-Options DENY, CORP same-origin) on every
answer, refusals too.

The known limit (accepted): a site's script can open a same-origin page in a popup and read its
DOM, since CSP does not govern a popup's navigation. At its worst that reads the files of the
other projects the reviewer may see and, through Access's identity page, the reviewer's
identity, email included. Only the owner and the agents publish sites; the owner guide
(docs/demo-remote-access.md "Hosted sites") says to upload only sites the owner trusts.

Credentials: as the demo listener's (kitlib.hubsite.demo "Credentials"): via_header False, the
gate reads only tunnel.HEADER, the handler reads only Service-Worker, and the access line holds
no header and no query. A write needs an https Origin that names its Host, and it has no route
to write to.
"""
import os

from . import demo, httpd

VIA = 'view'
ORIGIN_SCHEME = 'https'
NOT_FOUND = 'there is nothing at this path'
OCTETS = 'application/octet-stream'
# the types a site needs beyond httpd's ten (which it does not relist)
TYPES = dict(httpd.CONTENT_TYPES, **{
    '.htm': httpd.CONTENT_TYPES['.html'],
    '.mjs': httpd.CONTENT_TYPES['.js'],
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.gif': 'image/gif',
    '.webp': 'image/webp',
    '.avif': 'image/avif',
    '.wasm': 'application/wasm',            # what WebAssembly.instantiateStreaming needs
    '.woff': 'font/woff',
    '.ttf': 'font/ttf',
    '.otf': 'font/otf',
    '.mp3': 'audio/mpeg',
    '.ogg': 'audio/ogg',
    '.oga': 'audio/ogg',
    '.wav': 'audio/wav',
    '.webm': 'video/webm',
    '.mp4': 'video/mp4',
    '.pck': OCTETS,                         # a Godot export's pack
    '.bin': OCTETS,
})


def csp(view_host, project, version, connect=()):
    """The Content-Security-Policy of the site version `project` `version` on `view_host`, with
    the outside origins `connect` in connect-src only (module docstring, "The fixed headers")."""
    v = demo.site_url(view_host, project, version)
    return ("default-src {v}; script-src {v} 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' "
            "blob:; style-src {v} 'unsafe-inline'; img-src {v} data: blob:; "
            "media-src {v} data: blob:; font-src {v} data:; connect-src {v} blob:{c}; "
            "worker-src {v} blob:; frame-src 'none'; object-src 'none'; base-uri 'self'; "
            "form-action {v}; frame-ancestors 'none'").format(
                v=v, c=''.join(' ' + origin for origin in connect))


def headers(view_host, project, version, site):
    """The fixed headers of an answer from the site version `project` `version`: its CSP, COOP
    same-origin, and COEP require-corp when `site` (a settings.Site, or None for the
    defaults) is isolated."""
    out = [('Content-Security-Policy',
            csp(view_host, project, version, site.connect if site is not None else ())),
           ('Cross-Origin-Opener-Policy', 'same-origin')]
    if site is not None and site.isolated:
        out.append(('Cross-Origin-Embedder-Policy', 'require-corp'))
    return tuple(out)


def _not_found():
    return httpd.refusal(404, 'not_found', NOT_FOUND, 'path')


def _host_rule(view_host):
    """httpd's host_rule for the view host: its name, case-blind, with no port or a port of
    digits; anything else (no Host, another name) is False."""
    def rule(host, _port):
        name, colon, port = (host or '').partition(':')
        return name.lower() == view_host and (not colon or (port.isascii() and port.isdigit()))
    return rule


def _handler(view, store):
    """The view listener's fallback: one site file, or the one 404 (module docstring)."""
    sites = {(s.project, s.version): s for s in view.sites}

    def answer(request):
        if request.headers is not None and request.headers.get_all('Service-Worker'):
            return _not_found()
        if not request.path.startswith(demo.SITES):
            return _not_found()
        parts = request.path[len(demo.SITES):].split('/', 2)
        if len(parts) != 3 or not parts[2]:
            return _not_found()
        project, version, rest = parts
        if not demo.visible(request, project):
            return _not_found()
        content_type = TYPES.get(os.path.splitext(rest)[1].lower())
        if content_type is None:
            return _not_found()
        found = store.open_site_file(project, version, rest)
        if found is None:
            return _not_found()
        f, size, m = found
        return httpd.stream_response(f, size, content_type, headers(
            view.host, m['project'], m['version'], sites.get((m['project'], m['version']))))
    return answer


def start(settings, gate, store, log=None):
    """The view listener for `settings` (a settings.Settings whose demo.view is set), behind
    the demo listener's own `gate`, over the artifact store `store`: an httpd.Listener on the
    loopback address at settings.demo.view.port with no Api, bound and not started (module
    docstring). httpd.BindRefused when the port cannot be bound."""
    view = settings.demo.view
    lis = httpd.Listener((httpd.LOOPBACK, view.port), None, gate,
                         host_rule=_host_rule(view.host), via=VIA, via_header=False,
                         origin_scheme=ORIGIN_SCHEME, log=log)
    lis.fallback = _handler(view, store)
    return lis
