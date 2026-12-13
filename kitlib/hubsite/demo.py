"""kitlib.hubsite.demo: the demo listener, the reviewers' door to the owner's demos.

  start(settings, roster, store=None, log=None, keys=None, now=None) -> httpd.Listener
        the demo listener on 127.0.0.1:settings.demo.port (settings: kitlib.hubclient.settings
        Settings; roster: kitlib.hubsite.reviewers.Roster), bound and not started, over the
        artifact store `store` (a kitlib.demosite.artifacts.Store, or None for none).
        DemoConfigError when the settings cannot serve it; httpd.BindRefused when the port
        cannot be bound.
  attach(lis, store, view_host=None)
        serve the store `store` on `lis`, bound by start and not yet started (serve opens the
        store only after the bind); `view_host`, the view listener's host, adds Open links.
  check(settings)               None when the settings can serve it, else DemoConfigError
  visible(request, project)     True when the request's reviewer may see `project`
  site_url(view_host, project, version, path='')
                                https://<view_host>/s/<project>/<version>/<path>
  SITES                         '/s/', the view host's one first segment (kitlib.hubsite.view)
  DemoGate                      its gate: a tunnel.Gate for the demo's own Access application
  DemoConfigError               str() is one of the fixed phrases NO_TEAM, NO_AUD, SAME_AUD,
                                BAD_TEAM
  HEALTH_PATH, PAGE_PATH        GET
  DOWNLOAD_PATH                 GET and HEAD, ?project=<name>&version=<name>
  FEEDBACK_PATH                 POST {project, version, text}: a reviewer's feedback
  SCRIPT_PATH                   GET: SCRIPT, the page's one script, fixed bytes
  VIA                           the source it records (it records nothing yet)

A door with no hub power (docs/modules/hub-design.md "Contract", "Four listeners"). It is never
given the hub's Api: httpd gives a listener with no Api no hub role, whatever its gate answers,
and answers every /api/ path that is not one of its own routes with a 404, so no hub route, the
pairing and stop routes among them, is reachable here. GET HEALTH_PATH answers {"ok": true} and
nothing more (it may leave the machine). GET PAGE_PATH lists the store's projects the reviewer
may see, each version newest first with its kind, size, date, changes and a download link, every
value HTML-escaped; when the view listener is on (attach's `view_host`), a site version also
has an Open link to its entry on the view host (site_url), a new tab with noopener and
noreferrer (kitlib.hubsite.view); with no store, or nothing published that the reviewer may
see, it is the fixed PAGE. GET or HEAD DOWNLOAD_PATH streams one version's payload as an
attachment named by its manifest (httpd "Streams"); a missing or unknown name, a kind switched off, or a project the
reviewer may not see, is the same 404. Every other path is a 404. It has no admin route: the
reviewer roster is changed through the hub's own routes on the owner's listeners
(kitlib.hubsite.apidemo); publishing is not a route here.

Feedback (kitlib.demosite.feedback, beside the store). Under each version the page has a form
and the reviewer's own entries on that version, each escaped like every other value, so a text
is shown and never read as markup; a feedback file that cannot be read leaves them out and the
page serves. SCRIPT (no inline script, and no value of any request in it) posts the form to
FEEDBACK_PATH as JSON and shows the answer's message as text. FEEDBACK_PATH takes exactly the
keys project, version and text (any other key, a file among them, is 400 `invalid`, field body):
a project the reviewer may not see, or a version the store does not serve, is the 404 a download
gets; then 400 `invalid` (the field at fault), 409 `conflict` (the version's feedback is full),
429 `busy` with Retry-After (the reviewer's day bound), 503 `store` (FEEDBACK_SAYS, fixed: the
store's own words name its folder); 200 {ok, entry: {n, at}}. With no store there is neither
form nor route.

What a reviewer sees: only the projects on its own roster row (request.reviewer.projects), as
visible() judges for each request (the view listener asks it too). A project not on that row
is left off the page, and its download is refused before the store names any file of it, with
the 404 an unknown name gets, so a reviewer cannot tell another's project from none.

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
Accept-Encoding). httpd's access line holds no header and no query. The values a request sends
that a route reads are DOWNLOAD_PATH's query, two names checked against the store's own
patterns before any file is named, and FEEDBACK_PATH's body, kept only once feedback.clean()
passes it; what an answer shows comes from the store's manifests and the reviewer's own kept
feedback, escaped, never from the request itself.

Like the tunnel listener: no Host rule (the tunnel program hands on the public host name), and
a write needs an `https` Origin that names its Host. Closing: the hub stops its gate as it stops
the tunnel's (tunnel.Gate.stop).
"""
import html
import urllib.parse

from kitlib.demosite import feedback

from . import access, httpd, tunnel

VIA = 'demo'
ORIGIN_SCHEME = 'https'         # a reviewer's browser reaches the demo's public name over https
HEALTH_PATH = '/health'
PAGE_PATH = '/'
DOWNLOAD_PATH = '/download'
DOWNLOAD_TYPE = 'application/octet-stream'
FEEDBACK_PATH = '/feedback'
SCRIPT_PATH = '/feedback.js'
SITES = '/s/'                   # the view host's one first segment: /s/<project>/<version>/...
FEEDBACK_KEYS = frozenset(('project', 'version', 'text'))
FEEDBACK_SAYS = 'the feedback could not be kept just now; try again in a moment'
SCRIPT = (b"'use strict';\n"
          b"document.addEventListener('submit', function (ev) {\n"
          b"  var form = ev.target;\n"
          b"  if (!form.classList || !form.classList.contains('feedback')) { return; }\n"
          b"  ev.preventDefault();\n"
          b"  var out = form.querySelector('output');\n"
          b"  out.textContent = 'Sending...';\n"
          b"  fetch('" + FEEDBACK_PATH.encode('ascii') + b"', {method: 'POST', headers: "
          b"{'Content-Type': 'application/json'},\n"
          b"    body: JSON.stringify({project: form.dataset.project, version: "
          b"form.dataset.version,\n"
          b"                          text: form.querySelector('textarea').value})})\n"
          b"    .then(function (r) { return r.json().then(function (b) { return [r.ok, b]; }); })\n"
          b"    .then(function (a) {\n"
          b"      if (a[0]) { location.reload(); return; }\n"
          b"      out.textContent = (a[1].error && a[1].error.message) || 'Not sent';\n"
          b"    }, function () { out.textContent = 'Not sent: the demo could not be reached'; });\n"
          b"});\n")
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


def site_url(view_host, project, version, path=''):
    """The URL of `path` in a site version on the view host: https://<view_host>/s/<project>/
    <version>/<path> (SITES)."""
    return 'https://%s%s%s/%s/%s' % (view_host, SITES, project, version, path)


def _open_link(view_host, m):
    """The Open link of a site version on the view host, escaped; '' with no view host or for
    any other kind."""
    if not view_host or m['kind'] != 'site':
        return ''
    return ' <a href="%s" target="_blank" rel="noopener noreferrer">Open</a>' % html.escape(
        site_url(view_host, m['project'], m['version'], m['entry']), quote=True)


def _listing(projects, mine, view_host=None):
    """The page of `projects` (Store.projects()), with a feedback form under each version and
    `mine` ({(project, version): [entry, ...]}, the reviewer's own feedback), every value
    escaped. With `view_host`, a site version has an Open link to it on the view host."""
    e = lambda v: html.escape(str(v), quote=True)       # noqa: E731
    out = ['<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width, initial-scale=1">'
           '<title>Demo</title><script src="%s" defer></script></head>\n'
           '<body><h1>Demo</h1>\n' % SCRIPT_PATH]
    for project, _repo, versions in projects:
        out.append('<section><h2>%s</h2>\n' % e(project))
        for m in versions:
            link = '%s?%s' % (DOWNLOAD_PATH, urllib.parse.urlencode(
                (('project', m['project']), ('version', m['version']))))
            sent = mine.get((m['project'], m['version']), ())
            out.append('<article><h3>%s</h3><p>%s, %s, %s</p><ul>%s</ul>'
                       '<p><a href="%s" download>%s</a>%s</p>'
                       '<form class="feedback" data-project="%s" data-version="%s">'
                       '<textarea name="text" maxlength="%d" required></textarea>'
                       '<button type="submit">Send feedback</button><output></output></form>'
                       '%s</article>\n' % (
                           e(m['version']), e(m['kind']), e(_size(m['size'])),
                           e(m['created_at'][:10]),
                           ''.join('<li>%s</li>' % e(c) for c in m['changes']),
                           e(link), e(m['filename']), _open_link(view_host, m),
                           e(m['project']), e(m['version']),
                           feedback.MAX_TEXT,
                           ('<ul class="sent">%s</ul>' % ''.join(
                               '<li><time>%s</time> <span style="white-space: pre-wrap">%s'
                               '</span></li>' % (e(f['at']), e(f['text'])) for f in sent))
                           if sent else ''))
        out.append('</section>\n')
    out.append('</body></html>\n')
    return ''.join(out).encode('utf-8')


def visible(request, project):
    """True when `request` is a reviewer's (role httpd.REVIEWER, request.reviewer set by
    DemoGate) whose projects hold the name `project`; False for anything else (module
    docstring, "What a reviewer sees")."""
    reviewer = request.reviewer
    return (request.role == httpd.REVIEWER and reviewer is not None
            and isinstance(project, str) and project in reviewer.projects)


def _mine(store, request, projects):
    """{(project, version): [entry, ...]} of the reviewer's own feedback on `projects`; a
    project whose feedback cannot be read has none shown."""
    out = {}
    for project, _repo, _versions in projects:
        try:
            found = feedback.entries(store.root, project)
        except feedback.Refused:
            continue
        for f in found:
            if f['reviewer'] == request.reviewer.name:
                out.setdefault((f['project'], f['version']), []).append(f)
    return out


def _script(request):
    return httpd.Response(200, SCRIPT, httpd.CONTENT_TYPES['.js'])


def _routes(store, view_host=None):
    notes = feedback.Feedback(store) if store is not None else None

    def page(request):
        projects = store.projects() if store is not None else []
        projects = [p for p in projects if visible(request, p[0])]
        body = (_listing(projects, _mine(store, request, projects), view_host) if projects
                else PAGE)
        return httpd.Response(200, body, httpd.CONTENT_TYPES['.html'])

    def post(request):
        body = request.body
        if type(body) is not dict or set(body) != FEEDBACK_KEYS:
            return httpd.refusal(400, 'invalid', 'the body is {project, version, text} and '
                                 'nothing else', 'body')
        if notes is None or not visible(request, body['project']):
            return httpd.refusal(404, 'not_found', 'there is no such version')
        try:
            entry = notes.post(body['project'], body['version'], request.reviewer.name,
                               body['text'])
        except feedback.TooMany as e:
            return httpd.refusal(429, httpd.BUSY, e.message, e.field,
                                 (('Retry-After', str(e.retry_after)),))
        except feedback.VersionFull as e:
            return httpd.refusal(409, 'conflict', e.message, e.field)
        except feedback.Refused as e:
            if e.field == 'store':
                return httpd.refusal(503, 'store', FEEDBACK_SAYS, 'store')
            if e.field == 'version':
                return httpd.refusal(404, 'not_found', 'there is no such version')
            return httpd.refusal(400, 'invalid', e.message, e.field)
        return httpd.json_response(200, {'ok': True, 'entry': {'n': entry['n'],
                                                               'at': entry['at']}})

    def download(request):
        query = request.query or {}
        project, found = query.get('project'), None
        # who may see the project first: no file of another's project is ever opened
        if store is not None and visible(request, project):
            found = store.open_payload(project, query.get('version'))
        if found is None:
            return httpd.refusal(404, 'not_found', 'there is no such download')
        file, size, manifest = found
        return httpd.stream_response(file, size, DOWNLOAD_TYPE, (
            ('Content-Disposition', 'attachment; filename="%s"' % manifest['filename']),))

    routes = {('GET', HEALTH_PATH): _health, ('GET', PAGE_PATH): page,
              ('GET', DOWNLOAD_PATH): download, ('HEAD', DOWNLOAD_PATH): download}
    if notes is not None:
        routes.update({('GET', SCRIPT_PATH): _script, ('POST', FEEDBACK_PATH): post})
    return routes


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


def attach(lis, store, view_host=None):
    """Serve the artifact store `store` on `lis`, a demo listener from start that is bound and
    not yet started: serve opens the store only once the port is bound, so a demo that cannot
    listen never makes the store's folder. With `view_host` (the view listener's host, which
    serve passes only when that listener was made) a site version on the page has an Open
    link there; serve calls this once."""
    lis.routes.update(_routes(store, view_host))
