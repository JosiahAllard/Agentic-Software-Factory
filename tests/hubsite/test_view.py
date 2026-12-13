"""kitlib.hubsite.view: the view listener, a reviewer's site versions on their own host behind
the demo's gate, with fixed headers. Every listener test binds port 0 on the loopback address,
talks to it over a real socket, and stops what it started."""
import hashlib
import io
import os
import shutil
import tempfile
import unittest
import zipfile

from kitlib.demosite import artifacts
from kitlib.hubclient import settings as hub_settings
from kitlib.hubsite import demo, httpd, reviewers, view
from tests.hubsite import httpfix
from tests.hubsite.httpfix import TIMEOUT, send

CHURN = httpfix.ChurnGuard(__name__, 64)
HOST = 'view.example.com'
REPO = 'example.invalid/owner/game'
FILES = {'web/index.html': b'<p>play</p>', 'web/app.js': b'go()', 'web/game.wasm': b'\0asm',
         'web/game.pck': b'pack', 'web/notes.xyz': b'what'}


def setUpModule():
    CHURN.start()


def tearDownModule():
    CHURN.check()


def view_settings(sites=()):
    return hub_settings.Settings(
        port=1, tunnel_port=2, store=None, commit_every_s=1, push=False, backlog_refresh_s=30,
        access=hub_settings.Access('', '', ()),
        demo=hub_settings.Demo(3, 'aud', None, hub_settings.View(0, HOST, tuple(sites))))


class StubGate(object):
    """A gate that lets every request in as a reviewer of `projects`."""

    def __init__(self, projects):
        self.reviewer = reviewers.Reviewer('reviewer-qqqqqq', frozenset(projects))

    def __call__(self, request):
        request.reviewer = self.reviewer
        return httpd.REVIEWER


class HeadersTest(unittest.TestCase):
    V = 'https://view.example.com/s/puzzlebox/1.0/'

    def directives(self, text):
        return {d.split()[0]: d.split()[1:] for d in text.split('; ')}

    def test_every_fetch_directive_is_the_versions_own_path_and_never_self(self):
        got = dict(view.headers(HOST, 'puzzlebox', '1.0', None))
        d = self.directives(got['Content-Security-Policy'])
        for name in ('default-src', 'script-src', 'style-src', 'img-src', 'media-src',
                     'font-src', 'connect-src', 'worker-src', 'form-action'):
            with self.subTest(directive=name):
                self.assertEqual(d[name][0], self.V)
                self.assertNotIn("'self'", d[name])
        self.assertEqual(d['frame-src'], ["'none'"])
        self.assertEqual(d['frame-ancestors'], ["'none'"])
        self.assertEqual(d['object-src'], ["'none'"])
        self.assertEqual(d['connect-src'], [self.V, 'blob:'])
        self.assertEqual(d['worker-src'], [self.V, 'blob:'])
        self.assertEqual(got['Cross-Origin-Opener-Policy'], 'same-origin')
        self.assertNotIn('Cross-Origin-Embedder-Policy', got)
        self.assertNotIn('sandbox', d)

    def test_an_allowed_origin_is_in_connect_src_only_and_isolation_adds_coep(self):
        site = hub_settings.Site('puzzlebox', '1.0', True,
                                 ('https://api.example.com', 'https://x.example.org:8443'))
        got = dict(view.headers(HOST, 'puzzlebox', '1.0', site))
        d = self.directives(got['Content-Security-Policy'])
        self.assertEqual(d['connect-src'], [self.V, 'blob:', 'https://api.example.com',
                                            'https://x.example.org:8443'])
        for name, values in d.items():
            if name != 'connect-src':
                self.assertNotIn('https://api.example.com', values)
        self.assertEqual(got['Cross-Origin-Embedder-Policy'], 'require-corp')
        self.assertEqual(got['Cross-Origin-Opener-Policy'], 'same-origin')
        off = dict(view.headers(HOST, 'puzzlebox', '1.0', site._replace(isolated=False)))
        self.assertNotIn('Cross-Origin-Embedder-Policy', off)

    def test_the_types_a_site_needs(self):
        self.assertEqual(view.TYPES['.wasm'], 'application/wasm')
        self.assertEqual(view.TYPES['.pck'], 'application/octet-stream')
        self.assertEqual(view.TYPES['.html'], httpd.CONTENT_TYPES['.html'])
        self.assertTrue(set(httpd.CONTENT_TYPES) < set(view.TYPES))


class ViewCase(unittest.TestCase):
    PROJECTS = ('puzzlebox',)
    SITES = ()

    def setUp(self):
        root = tempfile.mkdtemp(prefix='kit-hubview-')
        self.addCleanup(shutil.rmtree, root, True)
        self.store = artifacts.Store(os.path.join(root, 'store'),
                                     artifacts.Limits(1 << 20, 4 << 20, None))
        self.publish('puzzlebox', '1.0')
        self.publish('hiddenbox', '2.0')
        self.lines = []
        self.lis = view.start(view_settings(self.SITES), StubGate(self.PROJECTS), self.store,
                              log=lambda level, text: self.lines.append((level, text)))
        self.addCleanup(self.close)
        self.assertTrue(self.lis.start())
        self.port = self.lis.port
        self.opened = []
        real = self.store.open_site_file

        def recorded(*a):
            self.opened.append(a)
            return real(*a)
        self.store.open_site_file = recorded

    def publish(self, project, version):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as zf:
            for name, body in FILES.items():
                zf.writestr(name, body)
        data = data.getvalue()
        self.store.publish(project=project, version=version, kind='site',
                           filename='site.zip', stream=io.BytesIO(data), size=len(data),
                           sha256=hashlib.sha256(data).hexdigest(), changes=['First'],
                           repo='%s-%s' % (REPO, project), now=1765400000.0,
                           entry='web/index.html')

    def close(self):
        self.lis.close_door()
        self.assertTrue(self.lis.join(TIMEOUT), 'a handler thread outlived its listener')

    def get(self, path, headers=(), method='GET', host=HOST):
        return send(self.port, method, path, headers, host=host)

    def not_found(self, r):
        self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertEqual(r.json()['error']['message'], view.NOT_FOUND)


class ServeTest(ViewCase):
    def test_a_site_file_streams_with_the_fixed_headers(self):
        r = self.get('/s/puzzlebox/1.0/web/index.html')
        self.assertEqual((r.status, r.body), (200, b'<p>play</p>'))
        self.assertEqual(r.header('Content-Type'), [httpd.CONTENT_TYPES['.html']])
        csp = r.header('Content-Security-Policy')[0]
        self.assertTrue(csp.startswith('default-src https://%s/s/puzzlebox/1.0/;' % HOST))
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(r.header('Cross-Origin-Opener-Policy'), ['same-origin'])
        self.assertEqual(r.header('Cross-Origin-Embedder-Policy'), [])
        self.assertEqual(r.header('X-Frame-Options'), ['DENY'])
        self.assertEqual(r.header('X-Content-Type-Options'), ['nosniff'])
        self.assertEqual(r.header('Cache-Control'), ['no-store'])
        self.assertIsNone(self.lis.api)
        self.assertEqual([t for level, t in self.lines if level == 'access'],
                         ['127.0.0.1 GET /s/puzzlebox/1.0/web/index.html 200 reviewer'])

    def test_head_sends_the_headers_and_no_body(self):
        r = self.get('/s/puzzlebox/1.0/web/app.js', method='HEAD')
        self.assertEqual((r.status, r.body), (200, b''))
        self.assertEqual(r.header('Content-Length'), ['4'])
        self.assertEqual(r.header('Content-Type'), [httpd.CONTENT_TYPES['.js']])
        self.assertEqual(len(r.header('Content-Security-Policy')), 1)

    def test_wasm_and_a_godot_pack_have_their_types_and_an_unknown_extension_is_a_404(self):
        r = self.get('/s/puzzlebox/1.0/web/game.wasm')
        self.assertEqual((r.status, r.header('Content-Type')), (200, ['application/wasm']))
        r = self.get('/s/puzzlebox/1.0/web/game.pck')
        self.assertEqual((r.status, r.header('Content-Type')),
                         (200, ['application/octet-stream']))
        self.not_found(self.get('/s/puzzlebox/1.0/web/notes.xyz'))
        self.assertEqual(len(self.opened), 2)       # the unknown type never reached the store

    def test_another_reviewers_project_is_the_unknown_names_404_and_the_store_is_never_asked(self):
        unknown = self.get('/s/nobox/1.0/web/index.html')
        for method in ('GET', 'HEAD'):
            with self.subTest(method=method):
                r = self.get('/s/hiddenbox/2.0/web/index.html', method=method)
                self.assertEqual(r.status, 404)
                if method == 'GET':
                    self.assertEqual(r.body, unknown.body)
        self.assertEqual(self.opened, [])

    def test_a_service_worker_fetch_is_a_404_and_the_store_is_never_asked(self):
        path = '/s/puzzlebox/1.0/web/app.js'
        for headers in ([('Service-Worker', 'script')], [('Service-Worker', '')],
                        [('Service-Worker', 'x')],
                        [('Service-Worker', 'script'), ('Service-Worker', 'script')],
                        [('service-worker', 'script')]):
            with self.subTest(headers=headers):
                self.not_found(self.get(path, headers))
        self.assertEqual(self.opened, [])
        self.assertEqual(self.get(path).status, 200)

    def test_a_path_not_under_s_or_not_plain_is_a_404(self):
        for path in ('/puzzlebox/1.0/web/index.html', '/', '/s/', '/s/puzzlebox/',
                     '/s/puzzlebox/1.0/', '/s/puzzlebox/1.0', '/S/puzzlebox/1.0/web/index.html',
                     '/s/puzzlebox/1.0/web/%2e%2e/web/index.html',
                     '/s/puzzlebox/1.0/web/../web/index.html',
                     '/s/puzzlebox/1.0/web\\index.html', '/s/puzzlebox/1.0//web/index.html',
                     '/s/puzzlebox/1.0/../../hiddenbox/2.0/manifest.json',
                     '/s/puzzlebox/1.0/../payload.html', '/s/puzzlebox/9.9/web/index.html',
                     '/s/puzzlebox/%2e%2e/web/index.html', '/s/../1.0/web/index.html',
                     '/cdn-cgi/access/get-identity', '/index.html'):
            with self.subTest(path=path):
                self.not_found(self.get(path))

    def test_the_wrong_host_is_a_403(self):
        for host in ('demo.example.com', '127.0.0.1:%d' % self.port, 'view.example.com.evil',
                     'xview.example.com', 'view.example.com:x', False):
            with self.subTest(host=host):
                r = self.get('/s/puzzlebox/1.0/web/index.html', host=host)
                self.assertEqual((r.status, r.json()['error']['field']), (403, 'host'))
        for host in ('VIEW.example.com', 'view.example.com:443'):
            with self.subTest(host=host):
                self.assertEqual(self.get('/s/puzzlebox/1.0/web/index.html', host=host).status,
                                 200)

    def test_no_hub_route_and_no_write(self):
        r = self.get('/api/health')
        self.assertEqual((r.status, r.code()), (404, 'not_found'))
        r = send(self.port, 'POST', '/s/puzzlebox/1.0/web/index.html',
                 [('Content-Type', 'application/json'), ('Origin', 'https://' + HOST)], b'{}',
                 host=HOST)
        self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertEqual(self.opened, [])


class IsolatedTest(ViewCase):
    SITES = (hub_settings.Site('puzzlebox', '1.0', True, ('https://api.example.com',)),)

    def test_the_versions_entry_sets_coep_and_its_connect_origins(self):
        r = self.get('/s/puzzlebox/1.0/web/index.html')
        self.assertEqual(r.header('Cross-Origin-Embedder-Policy'), ['require-corp'])
        self.assertIn('connect-src https://%s/s/puzzlebox/1.0/ blob: https://api.example.com;'
                      % HOST, r.header('Content-Security-Policy')[0])


if __name__ == '__main__':
    unittest.main()
