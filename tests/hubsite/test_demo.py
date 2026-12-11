"""kitlib.hubsite.demo: the demo listener, a door with no hub power. Every test binds port 0 on
the loopback address, talks to it over a real socket, and stops what it started."""
import json
import re
import shutil
import tempfile
import unittest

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
    def setUp(self):
        self.lines = []
        self.lis = demo.start(hub_settings.Demo(0), log=lambda level, text:
                              self.lines.append((level, text)))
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
