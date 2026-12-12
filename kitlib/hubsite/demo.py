"""kitlib.hubsite.demo: the demo listener, the reviewers' door to the owner's demos.

  start(settings, roster, store=None, log=None, keys=None, now=None) -> httpd.Listener
        the demo listener on 127.0.0.1:settings.demo.port (settings: kitlib.hubclient.settings
        Settings; roster: kitlib.hubsite.reviewers.Roster), bound and not started, over the
        artifact store `store` (a kitlib.demosite.artifacts.Store, or None for none).
        DemoConfigError when the settings cannot serve it; httpd.BindRefused when the port
        cannot be bound.
  attach(lis, store)
        serve the store `store` on `lis`, bound by start and not yet started (serve opens the
        store only after the bind).
  check(settings)               None when the settings can serve it, else DemoConfigError
  DemoGate                      its gate: a tunnel.Gate for the demo's own Access application
  DemoConfigError               str() is one of the fixed phrases NO_TEAM, NO_AUD, SAME_AUD,
                                BAD_TEAM
  HEALTH_PATH, PAGE_PATH        GET
  DOWNLOAD_PATH                 GET and HEAD, ?project=<name>&version=<name>
  VIA                           the source it records (it records nothing yet)

A door with no hub power (docs/modules/hub-design.md "Contract", "Three listeners"). It is never
given the hub's Api: httpd gives a listener with no Api no hub role, whatever its gate answers,
and answers every /api/ path that is not one of its own routes with a 404, so no hub route, the
pairing and stop routes among them, is reachable here. GET HEALTH_PATH answers {"ok": true} and
nothing more (it may leave the machine). GET PAGE_PATH lists the store's projects the reviewer
may see, each version newest first with its kind, size, date, changes and a download link, every
value HTML-escaped; with no store, or nothing published that the reviewer may see, it is the
fixed PAGE. GET or HEAD DOWNLOAD_PATH streams one version's payload as an attachment named by
its manifest (httpd "Streams"); a missing or unknown name, a kind switched off, or a project the
reviewer may not see, is the same 404. Every other path is a 404. It has no admin route: the
reviewer roster is changed through the hub's own routes on the owner's listeners
(kitlib.hubsite.apidemo); publishing is not a route here.

What a reviewer sees: only the projects on its own roster row (request.reviewer.projects), as
_visible() judges for each request. A project not on that row is left off the page, and its
download is refused before the store names any file of it, with the 404 an unknown name gets,
so a reviewer cannot tell another's project from none.

Who may pass: a reviewer, behind two locks. The demo has its own Cloudflare Access application,
a second one beside the owner's: same team (hub.access.team), its own audience tag
(hub.demo.aud, which settings.check refuses when it is the owner's, and check() here refuses
again). DemoGate is tunnel.Gate with three things changed and nothing else: its audience is the
demo's, so a token of the owner's application is refused here (wrong-audience) and a token of
the demo's is refused by the tunnel listener; its allow-list is the roster's emails at the
moment of the request (an empty roster lets nobody in); and a token that passes makes no owner
and no strong mark: the gate finds the token's email on the roster (reviewers.Roster.find), sets
request.reviewer to that Reviewer (a pseudonym and its projects, never the email) and answers
httpd.REVIEWER, the one role httpd gives a listener with no Api. An email that left the roster
after the token was checked is refused (email-not-allowed), so a removal shuts the door at once,
whatever the reviewer's Access session says. Every path needs the token, GET health included,
and a refused request gets the tunnel's one answer (403, field `access`).

What the log says. The tunnel gate's lines (kitlib.hubsite.tunnel, "What the log says") with
REFUSAL_LINE: a reason and fixed details, never a token, a claim or an email. An empty roster is
refused as email-not-allowed with the detail NO_REVIEWERS, a 'note' like any token's fault.

Credentials. A local browser sends the owner's hub session cookie (auth.cookie_name) to any
loopback port, and a request may carry an Authorization header. Nothing here reads, logs or
stores a Cookie or an Authorization header: the gate reads the one header tunnel.HEADER, the
routes read none, and the listener is made with via_header False, so httpd reads no client
header beyond what its own steps need (Host, Origin, Content-Type, Content-Length,
Accept-Encoding). httpd's access line holds no header and no query. The one value a request
sends that a route reads is DOWNLOAD_PATH's query, two names checked against the store's own
patterns before any file is named; what an answer shows comes from the store's manifests, never
from the request, so none can echo what a request sent.

Like the tunnel listener: no Host rule (the tunnel program hands on the public host name), and
a write needs an `https` Origin that names its Host. Closing: the hub stops its gate as it stops
the tunnel's (tunnel.Gate.stop).
"""
import html
import urllib.parse

from . import access, httpd, tunnel

VIA = 'demo'
ORIGIN_SCHEME = 'https'         # a reviewer's browser reaches the demo's public name over https
HEALTH_PATH = '/health'
PAGE_PATH = '/'
DOWNLOAD_PATH = '/download'
DOWNLOAD_TYPE = 'application/octet-stream'
PAGE = (b'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        b'<meta name="viewport" content="width=device-width, initial-scale=1">'
        b'<title>Demo</title></head>\n<body><h1>Demo</h1><p>Not open yet.</p></body></html>\n')
REFUSAL_LINE = 'the demo listener refused a request: %s'
NO_REVIEWERS = 'no reviewer is on the list'
NOT_LISTED = 'email-not-allowed'

# why the listener does not start: fixed words, for the console and for GET health. None holds
# a value of the settings.
NO_TEAM = 'no Access team name is set (hub.access.team): the demo\'s application is in that team'
NO_AUD = 'no demo audience tag is set (hub.demo.aud)'
SAME_AUD = ('the demo audience tag is the owner\'s (hub.demo.aud is hub.access.aud): the demo '
            'needs its own Access application')
BAD_TEAM = 'the Access team name is not one DNS label (hub.access.team)'
_PROBE_EMAILS = ('probe@example.invalid',)


class DemoConfigError(Exception):
    """The settings cannot serve the demo listener; str() is the fixed phrase."""


def check(settings):
    """None when `settings` (a settings.Settings whose demo is set) can serve the demo listener;
    DemoConfigError otherwise. The team is put to access.verify with no token, as tunnel.check
    does, so this never calls good a team verify would refuse on every request."""
    team, aud = settings.access.team, settings.demo.aud
    if not team:
        raise DemoConfigError(NO_TEAM)
    if not aud:
        raise DemoConfigError(NO_AUD)
    if aud == settings.access.aud:
        raise DemoConfigError(SAME_AUD)
    try:
        access.verify(None, {}, team, aud, _PROBE_EMAILS, 0)
    except access.AccessError as e:
        if e.reason == 'malformed':
            return None
        raise DemoConfigError(BAD_TEAM if e.reason == 'bad-team' else NO_AUD) from None
    raise DemoConfigError(BAD_TEAM)         # verify let no token pass: never call that good


class DemoGate(tunnel.Gate):
    """The demo listener's gate (module docstring, "Who may pass"): tunnel.Gate with the demo's
    audience tag, the roster's emails as its allow-list, and a reviewer for an owner."""

    LINE = REFUSAL_LINE

    def __init__(self, settings, roster, keys, now=None, log=None, clock=None):
        tunnel.Gate.__init__(self, settings.access._replace(aud=settings.demo.aud, emails=()),
                             keys, now=now, log=log, clock=clock)
        self._roster = roster

    def _allowed_emails(self):
        emails = self._roster.emails()
        if not emails:                  # verify refuses an empty list as the server's fault
            raise access.AccessError(NOT_LISTED, NO_REVIEWERS)
        return emails

    def _admit(self, request, claims):
        # the roster as it is now: a reviewer removed while the token was checked is refused
        reviewer = self._roster.find(claims.get('email'))
        if reviewer is None:
            raise access.AccessError(NOT_LISTED)
        request.reviewer = reviewer
        return httpd.REVIEWER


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


def _visible(request, project):
    """True when `request` is a reviewer's (role httpd.REVIEWER, request.reviewer set by
    DemoGate) whose projects hold the name `project`; False for anything else (module
    docstring, "What a reviewer sees")."""
    reviewer = request.reviewer
    return (request.role == httpd.REVIEWER and reviewer is not None
            and isinstance(project, str) and project in reviewer.projects)


def _routes(store):
    def page(request):
        projects = store.projects() if store is not None else []
        projects = [p for p in projects if _visible(request, p[0])]
        body = _listing(projects) if projects else PAGE
        return httpd.Response(200, body, httpd.CONTENT_TYPES['.html'])

    def download(request):
        query = request.query or {}
        project, found = query.get('project'), None
        # who may see the project first: no file of another's project is ever opened
        if store is not None and _visible(request, project):
            found = store.open_payload(project, query.get('version'))
        if found is None:
            return httpd.refusal(404, 'not_found', 'there is no such download')
        file, size, manifest = found
        return httpd.stream_response(file, size, DOWNLOAD_TYPE, (
            ('Content-Disposition', 'attachment; filename="%s"' % manifest['filename']),))

    return {('GET', HEALTH_PATH): _health, ('GET', PAGE_PATH): page,
            ('GET', DOWNLOAD_PATH): download, ('HEAD', DOWNLOAD_PATH): download}


def start(settings, roster, store=None, log=None, keys=None, now=None):
    """The demo listener for `settings` (a settings.Settings whose demo is set): an
    httpd.Listener on the loopback address at settings.demo.port with no Api and a DemoGate over
    `roster`, bound and not started (module docstring), over the artifact store `store` or none.
    `log(level, text)` gets httpd's and the gate's lines; `keys(team)` makes the gate's key
    source (None: access.KeyCache, which fetches nothing until a token asks for a key); `now` is
    the gate's. DemoConfigError, before any port is bound or key source made, when check()
    refuses; httpd.BindRefused when the port cannot be bound."""
    check(settings)
    source = (keys or access.KeyCache)(settings.access.team)
    return httpd.Listener((httpd.LOOPBACK, settings.demo.port), None,
                          DemoGate(settings, roster, source, now=now, log=log), host_rule=None,
                          routes=_routes(store), via=VIA, via_header=False,
                          origin_scheme=ORIGIN_SCHEME, log=log)


def attach(lis, store):
    """Serve the artifact store `store` on `lis`, a demo listener from start that is bound and
    not yet started: serve opens the store only once the port is bound, so a demo that cannot
    listen never makes the store's folder."""
    lis.routes.update(_routes(store))
