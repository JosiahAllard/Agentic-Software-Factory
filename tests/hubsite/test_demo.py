"""kitlib.hubsite.demo: the demo listener, a door with no hub power. Every test binds port 0 on
the loopback address, talks to it over a real socket, and stops what it started."""
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import unittest
import zipfile

from kitlib.demosite import artifacts
from kitlib.hubclient import settings as hub_settings
from kitlib.hubsite import api, auth, demo, httpd
from tests.hubsite import access_keys as ak
from tests.hubsite import httpfix
from tests.hubsite.httpfix import TIMEOUT, bearer, send

# the loopback ports this module's listeners leave in TIME_WAIT (httpfix.ChurnGuard); send()
# resets each connection, so the route walk's requests leave none
CHURN = httpfix.ChurnGuard(__name__, 64)
# what a request sends that no log line or answer may hold (credential hygiene)
MARKS = ('cookie-mark-7f3a', 'bearer-mark-91c2', 'access-mark-4be8')


def setUpModule():
    CHURN.start()


def tearDownModule():
    CHURN.check()


def filled(pattern):
    """A route pattern with every {name} segment filled in."""
    return re.sub(r'\{[a-z_]+\}', 'x1', pattern)


class DemoCase(unittest.TestCase):
    def store(self):
        """The artifact store the listener serves: none here."""
        return None

    def setUp(self):
        self.lines = []
        self.lis = demo.start(hub_settings.Demo(0), store=self.store(),
                              log=lambda level, text: self.lines.append((level, text)))
        self.addCleanup(self.close)
        self.assertTrue(self.lis.start())
        self.port = self.lis.port
        # hub tokens, as a hub beside it has them: they are no credential here
        self.tokens = tempfile.mkdtemp(prefix='kit-hubdemo-')
        self.addCleanup(shutil.rmtree, self.tokens, True)
        auth.ensure_tokens(self.tokens)
        self.owner = auth.read_token(self.tokens, auth.OWNER)
        self.agent = auth.read_token(self.tokens, auth.AGENT)

    def close(self):
        self.lis.close_door()
        self.assertTrue(self.lis.join(TIMEOUT), 'a handler thread outlived its listener')

    def ask(self, method, path, headers=()):
        """`method` `path` as a browser on the demo's public name would send it: a POST carries
        a JSON body and an https Origin that names its Host, so only routing can refuse it."""
        if method != 'POST':
            return send(self.port, method, path, list(headers))
        host = '%s:%d' % (httpd.LOOPBACK, self.port)
        return send(self.port, 'POST', path, [('Content-Type', 'application/json'),
                                              ('Origin', 'https://' + host)] + list(headers),
                    b'{}')

    def access(self):
        return [t for level, t in self.lines if level == 'access']


class RoutesTest(DemoCase):
    def test_health_and_the_page_answer_and_carry_no_role(self):
        r = self.ask('GET', demo.HEALTH_PATH)
        self.assertEqual((r.status, r.json()), (200, {'ok': True}))
        r = self.ask('GET', demo.PAGE_PATH)
        self.assertEqual((r.status, r.body), (200, demo.PAGE))
        self.assertEqual(r.header('Content-Type'), ['text/html; charset=utf-8'])
        self.assertIsNone(self.lis.api)
        self.assertEqual(self.access(), ['127.0.0.1 GET %s 200 -' % demo.HEALTH_PATH,
                                         '127.0.0.1 GET %s 200 -' % demo.PAGE_PATH])

    def test_every_hub_route_is_a_404_whatever_credential_comes_with_it(self):
        hub_paths = [(r.method, filled(r.pattern)) for r in api.ROUTES]
        hub_paths += [('POST', httpd.PAIR_ROUTE), ('POST', httpd.UNPAIR_ROUTE),
                      ('POST', httpd.STOP_ROUTE), ('POST', httpd.STRONG_PAIR_ROUTE),
                      ('GET', httpd.PAIR_PATH + '?code=x1')]
        self.assertGreater(len(hub_paths), 50)
        creds = ([bearer(self.owner)], [bearer(self.agent)],
                 [('Cf-Access-Jwt-Assertion', ak.token(ak.KEY_A))])
        for method, path in hub_paths:
            for headers in creds:
                with self.subTest(route='%s %s' % (method, path), cred=headers[0][0]):
                    r = self.ask(method, path, headers)
                    self.assertEqual((r.status, r.code()), (404, 'not_found'))
        roles = {line.rsplit(' ', 1)[1] for line in self.access()}
        self.assertEqual(roles, {'-'})
        self.assertEqual(len(self.access()), len(hub_paths) * len(creds))

    def test_any_other_path_is_a_404(self):
        for method, path in (('GET', '/x'), ('HEAD', demo.PAGE_PATH + 'index.html'),
                             ('POST', demo.HEALTH_PATH), ('POST', demo.PAGE_PATH)):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.ask(method, path).status, 404)


class ArtifactsTest(DemoCase):
    REPO = 'example.invalid/owner/game'

    def store(self):
        root = tempfile.mkdtemp(prefix='kit-hubdemo-art-')
        self.addCleanup(shutil.rmtree, root, True)
        self.artifacts = artifacts.Store(os.path.join(root, 'store'),
                                         artifacts.Limits(1 << 20, 4 << 20, None))
        return self.artifacts

    def publish(self, version, data, now, **kw):
        args = dict(project='puzzlebox', version=version, kind='download',
                    filename='puzzlebox-%s.exe' % version, stream=io.BytesIO(data),
                    size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                    changes=['Version %s' % version], repo=self.REPO, now=now)
        args.update(kw)
        return self.artifacts.publish(**args)

    def test_the_page_lists_versions_newest_first_with_every_value_escaped(self):
        self.publish('1.0', b'one', 1765400000.0, changes=['<script>alert(1)</script> & more'])
        self.publish('1.1', b'two', 1765500000.0)
        r = self.ask('GET', demo.PAGE_PATH)
        self.assertEqual(r.status, 200)
        page = r.body.decode('utf-8')
        self.assertNotIn('<script>', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt; &amp; more', page)
        self.assertLess(page.index('<h3>1.1</h3>'), page.index('<h3>1.0</h3>'))
        self.assertIn('href="/download?project=puzzlebox&amp;version=1.0"', page)
        self.assertIn('2025-12-10', page)
        self.assertIn('puzzlebox-1.1.exe', page)
        self.assertNotIn(self.REPO, page)

    def test_a_download_streams_the_payload_as_an_attachment_and_head_sends_no_body(self):
        data = os.urandom(200 << 10)
        self.publish('1.0', data, 1765400000.0)
        path = demo.DOWNLOAD_PATH + '?project=puzzlebox&version=1.0'
        r = self.ask('GET', path)
        self.assertEqual((r.status, r.body), (200, data))
        self.assertEqual(r.header('Content-Type'), [demo.DOWNLOAD_TYPE])
        self.assertEqual(r.header('Content-Disposition'),
                         ['attachment; filename="puzzlebox-1.0.exe"'])
        self.assertEqual(r.header('Content-Length'), [str(len(data))])
        r = self.ask('HEAD', path)
        self.assertEqual((r.status, r.body, r.header('Content-Length')),
                         (200, b'', [str(len(data))]))
        self.assertEqual(self.access()[0], '127.0.0.1 GET %s 200 -' % demo.DOWNLOAD_PATH)

    def test_an_unknown_bad_or_missing_name_is_a_404(self):
        self.publish('1.0', b'one', 1765400000.0)
        for query in ('', '?project=puzzlebox', '?project=puzzlebox&version=9',
                      '?project=..&version=1.0', '?project=puzzlebox&version=..%2F..',
                      '?project=puzzlebox&version=con', '?project=PUZZLEBOX&version=1.0'):
            with self.subTest(query=query):
                r = self.ask('GET', demo.DOWNLOAD_PATH + query)
                self.assertEqual((r.status, r.code()), (404, 'not_found'))

    def test_a_switched_off_kind_is_neither_listed_nor_served(self):
        site = io.BytesIO()
        with zipfile.ZipFile(site, 'w') as zf:         # a site's payload is a zip it unpacks
            zf.writestr('index.html', b'<p>site</p>')
        self.publish('site-1', site.getvalue(), 1765400000.0, kind='site', entry='index.html',
                     filename='site.zip')
        self.lis.close_door()
        self.lis.join(TIMEOUT)
        off = artifacts.Store(self.artifacts.root, artifacts.Limits(1 << 20, 4 << 20,
                                                                    ('download',)))
        self.lis = demo.start(hub_settings.Demo(0), store=off)
        self.assertTrue(self.lis.start())
        self.port = self.lis.port
        self.assertEqual(self.ask('GET', demo.PAGE_PATH).body, demo.PAGE)
        r = self.ask('GET', demo.DOWNLOAD_PATH + '?project=puzzlebox&version=site-1')
        self.assertEqual(r.status, 404)


class CredentialsTest(DemoCase):
    def test_no_credential_reaches_the_log_or_an_answer(self):
        headers = [('Cookie', '%s=%s' % (auth.cookie_name(self.port), MARKS[0])),
                   ('Authorization', 'Bearer ' + MARKS[1]),
                   ('Cf-Access-Jwt-Assertion', MARKS[2])]
        said = []
        for method, path in (('GET', demo.HEALTH_PATH), ('GET', demo.PAGE_PATH),
                             ('GET', api.BASE + '/health'), ('POST', api.BASE + '/todos'),
                             ('GET', '/x?%s' % MARKS[1])):
            r = self.ask(method, path, headers)
            said.append(json.dumps([r.headers, r.body.decode('utf-8')]))
        self.assertEqual(len(self.access()), 5)
        for mark in MARKS:
            for text in said + [t for _, t in self.lines]:
                self.assertNotIn(mark, text)


if __name__ == '__main__':
    unittest.main()
