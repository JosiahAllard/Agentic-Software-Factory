"""kitlib.hubsite.demo: the demo listener, the reviewers' door to the owner's demos.

  start(demo, log=None) -> httpd.Listener
        the demo listener on 127.0.0.1:demo.port (demo: kitlib.hubclient.settings.Demo), bound
        and not started. httpd.BindRefused when the port cannot be bound.
  HEALTH_PATH, PAGE_PATH        its two routes, both GET
  VIA                           the source it records (it records nothing yet)

A door with no hub power (docs/modules/hub-design.md "Contract", "Three listeners"). It is never
given the hub's Api: httpd gives a listener with no Api no role, whatever its gate answers, and
answers every /api/ path that is not one of its own routes with a 404, so no hub route, the
pairing and stop routes among them, is reachable here. Its gate answers None for every request:
there is no reviewer login yet, so it lets everyone through to its two fixed answers and to
nothing else. GET HEALTH_PATH answers {"ok": true} and nothing more (it may leave the machine);
GET PAGE_PATH answers a fixed placeholder page; every other path is a 404. It has no admin
route: the demo's admin is the hub's own routes on the owner's listeners.

Credentials. A local browser sends the owner's hub session cookie (auth.cookie_name) to any
loopback port, and a request may carry an Authorization or a Cf-Access-* header. Nothing here
reads, logs or stores a Cookie, an Authorization or any Cf-Access-* header: the gate reads no
header, the routes read none, and the listener is made with via_header False, so httpd reads no
client header beyond what its own steps need (Host, Origin, Content-Type, Content-Length,
Accept-Encoding). httpd's access line holds no header and no query, and every answer here is
fixed bytes, so none can echo what a request sent.

Like the tunnel listener: no Host rule (the tunnel program hands on the public host name), and
a write needs an `https` Origin that names its Host.
"""
from . import httpd

VIA = 'demo'
ORIGIN_SCHEME = 'https'         # a reviewer's browser reaches the demo's public name over https
HEALTH_PATH = '/health'
PAGE_PATH = '/'
PAGE = (b'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        b'<meta name="viewport" content="width=device-width, initial-scale=1">'
        b'<title>Demo</title></head>\n<body><h1>Demo</h1><p>Not open yet.</p></body></html>\n')


def _no_login(request):
    """The gate: no role for anyone, and nothing of the request read."""
    return None


def _health(request):
    return httpd.json_response(200, {'ok': True})


def _page(request):
    return httpd.Response(200, PAGE, httpd.CONTENT_TYPES['.html'])


def start(demo, log=None):
    """The demo listener for `demo` (a settings.Demo): an httpd.Listener on the loopback address
    at demo.port with no Api, bound and not started (module docstring). `log(level, text)` gets
    httpd's lines. httpd.BindRefused when the port cannot be bound."""
    return httpd.Listener((httpd.LOOPBACK, demo.port), None, _no_login, host_rule=None,
                          routes={('GET', HEALTH_PATH): _health, ('GET', PAGE_PATH): _page},
                          via=VIA, via_header=False, origin_scheme=ORIGIN_SCHEME, log=log)
