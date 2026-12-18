"""kitlib.hubsite.httpd: the loopback listener. Every test binds port 0 on the loopback address,
talks to it over a real socket, and stops what it started."""
import gzip
import http.client
import io
import json
import os
import select
import socket
import tempfile
import threading
import unittest
from unittest import mock

from kitlib import platform as kitplatform
from kitlib.hubsite import api, auth, httpd
from kitlib.hubsite.api import AGENT, ANY, BASE, OWNER
from tests.gitfixture import TempRepo
from tests.home import temp_home
from tests.hubsite import httpfix
from tests.hubsite import test_api_roles as roles
from tests.hubsite.httpfix import TIMEOUT, get, post, send
from tests.platforms import posix_only, windows_only

HEALTH = BASE + '/health'
TODOS = BASE + '/todos'


# the loopback ports this module's listeners leave in TIME_WAIT (httpfix.ChurnGuard)
# measured 16 on 11-04 (831 before send() reset its connections); 64 leaves 4x room
CHURN = httpfix.ChurnGuard(__name__, 64)


def setUpModule():
    CHURN.start()


def tearDownModule():
    CHURN.check()


class Recorder(object):
    """An Api that records what the listener passed it."""

    def __init__(self):
        self.calls = []
        self.raised = []            # the raise_unexpected of each call

    def call(self, method, path, role, body=None, query=None, via='', raise_unexpected=False):
        self.calls.append({'method': method, 'path': path, 'role': role, 'body': body,
                           'query': query, 'via': via})
        self.raised.append(raise_unexpected)
        return 200, {'ok': True}


class Broken(object):
    def call(self, *a, **kw):
        raise RuntimeError('boom in D:\\secret\\place')


class StepClock(object):
    """Stands in for httpd._clock: each thread's readings are 0, step, 2*step, ... A request is
    answered on a thread of its own and read twice, so it takes exactly `step` seconds whatever
    else runs at once."""

    def __init__(self, step):
        self.step = step
        self.local = threading.local()

    def __call__(self):
        n = getattr(self.local, 'n', 0)
        self.local.n = n + 1
        return n * self.step


class Large(object):
    """An Api whose every answer is a JSON body of several kilobytes, as GET snapshot's."""

    def call(self, *a, **kw):
        return 200, {'ok': True, 'rows': ['row %d' % i for i in range(2000)]}


# ------------------------------------------------------------------ compression
class GzipCase(httpfix.ListenerCase):
    # KIT-HUB-SNAPSHOT-EVERY-WAIT: GET snapshot (4.7 MB) went uncompressed to a browser that asks
    # for gzip, over the tunnel too
    def test_a_json_answer_is_gzipped_only_when_the_request_takes_gzip(self):
        lis = self.listener(Large())
        want = Large().call()[1]
        for accept, coded in (('gzip, deflate, br', True), ('GZIP', True), ('br;q=1, gzip;q=0.5', True),
                              (None, False), ('gzip;q=0', False), ('deflate, br', False), ('identity', False)):
            with self.subTest(accept=accept):
                r = get(lis.port, BASE + '/snapshot', self.owner,
                        [('Accept-Encoding', accept)] if accept is not None else [])
                self.assertEqual(r.status, 200)
                self.assertEqual(r.header('Vary'), ['Accept-Encoding'])
                self.assertEqual(r.header('Content-Encoding'), ['gzip'] if coded else [])
                self.assertEqual(r.header('Content-Length'), [str(len(r.body))])
                body = gzip.decompress(r.body) if coded else r.body
                self.assertEqual(json.loads(body.decode('utf-8')), want)
                if coded:
                    self.assertLess(len(r.body), len(body) // 4)

    def test_a_small_answer_goes_as_it_is(self):
        r = get(self.listener().port, HEALTH, self.owner, [('Accept-Encoding', 'gzip')])
        self.assertEqual(r.status, 200)
        self.assertEqual(r.header('Content-Encoding'), [])
        self.assertEqual(r.header('Vary'), [])
        self.assertIs(r.json()['ok'], True)


# ------------------------------------------------------------------ the address
class BindCase(httpfix.ListenerCase):
    def test_it_answers_on_the_port_it_bound(self):
        lis = self.listener()
        self.assertGreater(lis.port, 0)
        self.assertEqual(lis.url, 'http://127.0.0.1:%d' % lis.port)
        r = get(lis.port, HEALTH, self.owner)
        self.assertEqual(r.status, 200)
        self.assertIs(r.json()['ok'], True)
        self.assertEqual(r.header('Content-Type'), ['application/json'])

    def test_only_the_loopback_address_is_ever_bound(self):
        for host in ('0.0.0.0', '', 'localhost', '::1', '::', '127.0.0.2', '192.0.2.1',
                     'hub.example', None, 0):
            with self.subTest(host=host):
                with self.assertRaises(httpd.BindRefused):
                    httpd.Listener((host, 0), self.api, None)
        for addr in (None, 'x', (httpd.LOOPBACK,), (httpd.LOOPBACK, '0'), (httpd.LOOPBACK, -1),
                     (httpd.LOOPBACK, 65536), (httpd.LOOPBACK, True), (httpd.LOOPBACK, 0, 0)):
            with self.subTest(addr=addr):
                with self.assertRaises(httpd.BindRefused):
                    httpd.Listener(addr, self.api, None)

    def test_a_taken_port_is_refused_at_once_started_or_not(self):
        for start in (False, True):
            with self.subTest(started=start):
                lis = self.listener(start=start)
                with self.assertRaises(httpd.BindRefused) as c:
                    httpd.Listener((httpd.LOOPBACK, lis.port), self.api, None)
                self.assertIn('127.0.0.1:%d' % lis.port, str(c.exception))

    def test_a_stopped_listener_frees_its_port(self):
        lis = self.listener()
        port = lis.port
        self.assertEqual(get(port, HEALTH, self.owner).status, 200)
        self.assertTrue(lis.stop(TIMEOUT))
        again = httpd.Listener((httpd.LOOPBACK, port), self.api, None)
        self.addCleanup(again.stop, TIMEOUT)
        self.assertEqual(again.port, port)

    def test_start_and_stop_are_safe_to_repeat(self):
        lis = self.listener(start=False)
        self.assertTrue(lis.start())
        self.assertFalse(lis.start())
        self.assertTrue(lis.stop(TIMEOUT))
        self.assertTrue(lis.stop(TIMEOUT))
        self.assertFalse(lis.start(), 'a closed listener started again')

    def test_a_listener_that_never_started_stops_without_hanging(self):
        lis = self.listener(start=False)
        self.assertTrue(lis.stop(TIMEOUT))
        self.assertEqual(httpfix.http_threads(), [])


# ------------------------------------------------------------------ the gate and the host
class GateCase(httpfix.ListenerCase):
    def test_the_token_decides_the_role(self):
        lis = self.listener()
        owner = get(lis.port, HEALTH, self.owner)
        agent = get(lis.port, HEALTH, self.agent)
        self.assertEqual((owner.status, agent.status), (200, 200))
        self.assertIn('store', owner.json())                # the owner's alone (api.health)
        self.assertNotIn('store', agent.json())
        for token in (None, 'x' * 43, self.owner[:-1], self.owner + 'x'):
            with self.subTest(token=token):
                r = get(lis.port, HEALTH, token)
                self.assertEqual((r.status, r.code()), (403, 'forbidden'))

    def test_the_gate_sees_the_header_message_itself(self):
        seen = []

        def gate(request):
            seen.append(request.headers)
            return OWNER
        lis = self.listener(gate=gate)
        send(lis.port, 'GET', HEALTH, [('X-Twice', 'a'), ('X-Twice', 'b')])
        self.assertIsInstance(seen[0], http.client.HTTPMessage)
        self.assertEqual(seen[0].get_all('X-Twice'), ['a', 'b'])

    def test_a_doubled_authorization_header_gives_no_role(self):
        lis = self.listener()
        r = send(lis.port, 'GET', HEALTH, [httpfix.bearer(self.owner), httpfix.bearer(self.owner)])
        self.assertEqual((r.status, r.code()), (403, 'forbidden'))

    def test_the_gate_runs_before_anything_else_for_every_method(self):
        seen = []
        rec = Recorder()

        def gate(request):
            seen.append((request.method, request.path, request.role, request.body))
            return httpd.refusal(403, 'forbidden', 'the gate said no', 'gate')
        static = os.path.join(self.root, 'static')
        os.makedirs(static)
        with open(os.path.join(static, 'index.html'), 'w') as f:
            f.write('<p>page</p>')
        lis = self.listener(rec, gate=gate, static_dir=static,
                            routes={('GET', '/special'): lambda request: self.fail('routed')})
        sent = []
        for method in ('GET', 'HEAD', 'POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS', 'BREW'):
            for path in (HEALTH, '/', '/special', '/nothing/here', TODOS + '?x=1'):
                with self.subTest(method=method, path=path):
                    # a write that breaks every write rule: the gate must still answer first
                    body = b'{not json' if method in ('POST', 'PUT', 'PATCH') else None
                    r = send(lis.port, method, path, [('Content-Type', 'text/plain')], body,
                             host='evil.example')
                    sent.append((method, path.partition('?')[0], None, None))
                    self.assertEqual(r.status, 403)
                    if method != 'HEAD':
                        self.assertEqual(r.json()['error']['field'], 'gate')
        self.assertEqual(seen, sent)
        self.assertEqual(rec.calls, [])
        self.assertEqual(self.errors(), [])

    def test_a_listener_with_no_gate_refuses_everything(self):
        rec = Recorder()
        lis = self.listener(rec, gate=None)
        for method, path in (('GET', HEALTH), ('GET', '/'), ('POST', TODOS)):
            with self.subTest(method=method, path=path):
                r = send(lis.port, method, path, [httpfix.bearer(self.owner)])
                self.assertEqual((r.status, r.code()), (403, 'forbidden'))
        self.assertEqual(rec.calls, [])

    def test_a_gate_that_raises_lets_nothing_through(self):
        rec = Recorder()

        def gate(request):
            raise RuntimeError('gate broke in D:\\secret\\place')
        lis = self.listener(rec, gate=gate)
        r = get(lis.port, HEALTH, self.owner)
        self.assertEqual((r.status, r.code()), (500, 'internal'))
        self.assertEqual(r.json()['error']['message'], httpd.INTERNAL)
        self.assertNotIn(b'secret', r.body)
        self.assertEqual(rec.calls, [])
        self.assertEqual(len(self.errors()), 1)
        self.assertIn('gate broke', self.errors()[0])       # the log, and only the log

    def test_a_gate_answer_that_is_no_role_is_no_role(self):
        for answer in (None, '', ANY, 'Owner', 'admin', True, 1, ['owner'], ('owner',)):
            with self.subTest(answer=repr(answer)):
                rec = Recorder()
                lis = self.listener(rec, gate=lambda request, a=answer: a)
                send(lis.port, 'GET', HEALTH)
                self.assertEqual([c['role'] for c in rec.calls], [None])
                lis.close_door()
        # and the real Api refuses a caller with no role
        lis = self.listener(gate=lambda request: None)
        r = get(lis.port, HEALTH, self.owner)
        self.assertEqual((r.status, r.code()), (403, 'forbidden'))

    def test_the_role_and_the_via_reach_the_api(self):
        rec = Recorder()
        lis = self.listener(rec, via='relay:test')
        get(lis.port, BASE + '/backlog?repo=kit&fresh=1&repo=other', self.agent)
        post(lis.port, TODOS, {'title': 't'}, self.owner, via='web')
        post(lis.port, TODOS, None, self.owner)
        self.assertEqual(rec.calls, [
            {'method': 'GET', 'path': BASE + '/backlog', 'role': AGENT, 'body': None,
             'query': {'repo': 'kit', 'fresh': '1'}, 'via': 'relay:test'},
            {'method': 'POST', 'path': TODOS, 'role': OWNER, 'body': {'title': 't'},
             'query': {}, 'via': 'web'},
            {'method': 'POST', 'path': TODOS, 'role': OWNER, 'body': None, 'query': {},
             'via': 'relay:test'}])

    def test_a_via_that_is_no_plain_token_is_not_passed_on(self):
        rec = Recorder()
        lis = self.listener(rec)
        for said in ('WEB', 'we b', 'web\tx', '-web', 'w' * 41, '', 'web;drop'):
            with self.subTest(via=said):
                post(lis.port, TODOS, None, self.owner, headers=[(httpd.VIA_HEADER, said)])
                self.assertEqual(rec.calls[-1]['via'], '')
        post(lis.port, TODOS, None, self.owner,
             headers=[(httpd.VIA_HEADER, 'web'), (httpd.VIA_HEADER, 'cli')])
        self.assertEqual(rec.calls[-1]['via'], '', 'a doubled header named the transport')
        for said in ('web', 'cli', 'desktop-mcp', 'relay:phone_1.2'):
            with self.subTest(via=said):
                post(lis.port, TODOS, None, self.owner, via=said)
                self.assertEqual(rec.calls[-1]['via'], said)

    def test_a_listener_told_not_to_read_the_via_header_names_the_source_itself(self):
        rec = Recorder()
        lis = self.listener(rec, via='made-up', via_header=False)
        self.assertIs(lis.via_header, False)
        for said in ('web', 'cli', 'relay:phone_1.2', 'WEB', '', 'made-up'):
            with self.subTest(via=said):
                post(lis.port, TODOS, None, self.owner, headers=[(httpd.VIA_HEADER, said)])
                self.assertEqual(rec.calls[-1]['via'], 'made-up')
        post(lis.port, TODOS, None, self.owner,
             headers=[(httpd.VIA_HEADER, 'web'), (httpd.VIA_HEADER, 'cli')])
        post(lis.port, TODOS, None, self.owner)
        get(lis.port, BASE + '/backlog', self.agent, headers=[(httpd.VIA_HEADER, 'web')])
        self.assertEqual([call['via'] for call in rec.calls[-3:]], ['made-up'] * 3)
        # only True reads the header: a value that is merely truthy does not turn it on
        for flag, read in ((True, True), (False, False), (None, False), (0, False), (1, False),
                           ('yes', False)):
            with self.subTest(flag=flag):
                other = self.listener(rec, via='made-up', via_header=flag)
                self.assertIs(other.via_header, read)
                post(other.port, TODOS, None, self.owner, via='web')
                self.assertEqual(rec.calls[-1]['via'], 'web' if read else 'made-up')
        # and a listener made without it reads the header, as every listener did
        self.assertIs(self.listener(rec).via_header, True)

    def test_the_via_is_recorded_on_the_document(self):
        lis = self.listener()
        tid = post(lis.port, TODOS, {'title': 't'}, self.owner, via='web').json()['id']
        self.assertEqual(self.store.get('todos', tid)['via'], 'web')
        r = post(lis.port, '%s/%s/ack' % (TODOS, tid), None, self.agent, via='cli')
        self.assertEqual(r.status, 200)
        self.assertEqual(self.store.get('todos', tid)['via'], 'cli')
        tid = post(lis.port, TODOS, {'title': 't'}, self.owner).json()['id']
        self.assertEqual(self.store.get('todos', tid)['via'], 'api')

    def test_only_this_listeners_own_host_names_are_answered(self):
        lis = self.listener()
        port = lis.port
        for host in ('127.0.0.1:%d' % port, 'localhost:%d' % port, 'LOCALHOST:%d' % port):
            with self.subTest(host=host):
                r = send(port, 'GET', HEALTH, [httpfix.bearer(self.owner)], host=host)
                self.assertEqual(r.status, 200)
        for host in ('evil.example', 'evil.example:%d' % port, '127.0.0.1', 'localhost',
                     '127.0.0.1:%d' % (port + 1), '127.0.0.1:%d.evil.example' % port,
                     'localhost.evil.example:%d' % port, '[::1]:%d' % port, '0.0.0.0:%d' % port,
                     ' ', False):
            with self.subTest(host=host):
                for path in (HEALTH, '/'):
                    r = send(port, 'GET', path, [httpfix.bearer(self.owner)], host=host)
                    self.assertEqual((r.status, r.code()), (403, 'forbidden'))
                    self.assertEqual(r.json()['error']['field'], 'host')
        r = send(port, 'GET', HEALTH, [httpfix.bearer(self.owner), ('Host', 'evil.example')])
        self.assertEqual(r.status, 403, 'a second Host header was let through')

    def test_local_hosts(self):
        self.assertTrue(httpd.local_hosts('127.0.0.1:8790', 8790))
        self.assertTrue(httpd.local_hosts('LocalHost:8790', 8790))
        for host in (None, '', '127.0.0.1', '127.0.0.1:8791', 'localhost:08790', b'localhost:8790',
                     'localhost:8790 ', 'user@localhost:8790'):
            self.assertFalse(httpd.local_hosts(host, 8790), host)

    def test_other_methods_are_refused_and_nothing_allows_another_origin(self):
        rec = Recorder()
        lis = self.listener(rec)
        for method in ('PUT', 'DELETE', 'PATCH', 'OPTIONS', 'TRACE', 'CONNECT', 'BREW'):
            with self.subTest(method=method):
                r = send(lis.port, method, TODOS, httpfix.write_headers(lis.port, self.owner)
                         + [('Access-Control-Request-Method', 'POST')])
                self.assertEqual((r.status, r.code()), (405, 'invalid'))
                self.assertEqual(r.header('Allow'), ['GET, HEAD, POST'])
                self.assertEqual([n for n, _ in r.headers if n.lower().startswith('access-')], [])
        self.assertEqual(rec.calls, [])

    def test_every_answer_closes_and_says_little(self):
        lis = self.listener()
        for r in (get(lis.port, HEALTH, self.owner), get(lis.port, HEALTH), get(lis.port, '/'),
                  post(lis.port, TODOS, {'title': 't'}, self.owner),
                  send(lis.port, 'BREW', '/'), send(lis.port, 'GET', '/', host='evil.example')):
            with self.subTest(status=r.status):
                names = sorted(n.lower() for n, _ in r.headers)
                self.assertEqual(names, sorted([
                    'cache-control', 'connection', 'content-length', 'content-type',
                    'cross-origin-resource-policy', 'referrer-policy', 'x-content-type-options',
                    'x-frame-options'] + (['allow'] if r.status == 405 else [])))
                self.assertEqual(r.header('Connection'), ['close'])
                self.assertEqual(r.header('X-Content-Type-Options'), ['nosniff'])
                self.assertEqual(r.header('Cache-Control'), ['no-store'])
                self.assertEqual(r.header('Content-Length'), [str(len(r.body))])


# ------------------------------------------------------------------ writes
class WriteCase(httpfix.ListenerCase):
    def setUp(self):
        httpfix.ListenerCase.setUp(self)
        self.lis = self.listener()
        self.port = self.lis.port
        self.body = json.dumps({'title': 't'}).encode('utf-8')

    def write(self, headers, body=None, host=None, path=TODOS):
        before = self.store.revision
        r = send(self.port, 'POST', path, [httpfix.bearer(self.owner)] + headers,
                 self.body if body is None else body, host=host)
        if r.status != 200:
            self.assertEqual(self.store.revision, before, 'a refused write wrote')
        return r

    def good(self, host=None):
        return [('Content-Type', 'application/json'),
                ('Origin', 'http://' + (host or '127.0.0.1:%d' % self.port))]

    def test_a_write_with_the_right_headers_is_written(self):
        r = self.write(self.good())
        self.assertEqual(r.status, 200)
        self.assertEqual(self.store.get('todos', r.json()['id'])['title'], 't')
        r = self.write([('Content-Type', 'Application/JSON; charset=utf-8'), self.good()[1]])
        self.assertEqual(r.status, 200)
        host = 'localhost:%d' % self.port
        self.assertEqual(self.write(self.good(host), host=host).status, 200)

    def test_the_content_type_must_be_json(self):
        origin = self.good()[1]
        for ctype in (None, 'text/plain', 'application/x-www-form-urlencoded',
                      'multipart/form-data; boundary=x', 'application/jsonx', 'json', ''):
            with self.subTest(ctype=ctype):
                r = self.write([origin] + ([('Content-Type', ctype)] if ctype is not None else []))
                self.assertEqual((r.status, r.code()), (415, 'invalid'))
                self.assertEqual(r.json()['error']['field'], 'content-type')
        r = self.write(self.good() + [('Content-Type', 'application/json')])
        self.assertEqual(r.status, 415, 'a doubled Content-Type was let through')

    def test_the_origin_must_name_the_host_the_request_came_to(self):
        ctype = self.good()[0]
        port = self.port
        for origin in (None, 'null', '', 'http://evil.example', 'http://evil.example:%d' % port,
                       'http://127.0.0.1', 'http://127.0.0.1:%d' % (port + 1),
                       'http://localhost:%d' % port,          # not the Host this request names
                       'http://127.0.0.1:%d.evil.example' % port,
                       'http://evil.example@127.0.0.1:%d' % port,
                       'ftp://127.0.0.1:%d' % port, '127.0.0.1:%d' % port,
                       '//127.0.0.1:%d' % port, 'http://[::1'):
            with self.subTest(origin=origin):
                r = self.write([ctype] + ([('Origin', origin)] if origin is not None else []))
                self.assertEqual((r.status, r.code()), (403, 'forbidden'))
                self.assertEqual(r.json()['error']['field'], 'origin')
        r = self.write(self.good() + [('Origin', 'http://evil.example')])
        self.assertEqual(r.status, 403, 'a doubled Origin was let through')

    def test_the_origin_scheme_is_the_listeners_own_and_no_other(self):
        ctype = self.good()[0]
        # the local listener speaks http only: an https page is another origin
        r = self.write([ctype, ('Origin', 'https://127.0.0.1:%d' % self.port)])
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'origin'))
        self.assertEqual(self.lis.origin_scheme, 'http')
        # a listener behind a TLS front takes https and nothing else
        front = self.listener(origin_scheme='https')
        head = [httpfix.bearer(self.owner), ctype]
        before = self.store.revision
        for scheme in ('http', 'HTTP', 'ftp'):
            with self.subTest(scheme=scheme):
                r = send(front.port, 'POST', TODOS,
                         head + [('Origin', '%s://127.0.0.1:%d' % (scheme, front.port))], self.body)
                self.assertEqual((r.status, r.json()['error']['field']), (403, 'origin'))
        self.assertEqual(self.store.revision, before)
        r = send(front.port, 'POST', TODOS,
                 head + [('Origin', 'https://127.0.0.1:%d' % front.port)], self.body)
        self.assertEqual(r.status, 200)
        # a scheme that is neither is no listener at all: it could only refuse or wave through
        for bad in ('', 'ftp', 'HTTPS', None, 'http,https'):
            with self.subTest(origin_scheme=bad):
                with self.assertRaises(ValueError):
                    httpd.Listener((httpd.LOOPBACK, 0), self.api, None, origin_scheme=bad)

    def test_a_session_cookie_does_not_carry_a_write_from_another_origin(self):
        code = post(self.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        cookie = get(self.port, code).header('Set-Cookie')[0].split(';')[0]
        before = self.store.revision
        headers = [('Cookie', cookie), ('Content-Type', 'application/json')]
        r = send(self.port, 'POST', TODOS, headers + [('Origin', 'http://evil.example')], self.body)
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'origin'))
        r = send(self.port, 'POST', TODOS, headers, self.body)
        self.assertEqual(r.status, 403)
        r = send(self.port, 'POST', TODOS, [('Cookie', cookie), ('Content-Type', 'text/plain'),
                                            ('Origin', 'http://127.0.0.1:%d' % self.port)],
                 self.body)
        self.assertEqual(r.status, 415)
        self.assertEqual(self.store.revision, before)
        r = send(self.port, 'POST', TODOS, headers + [self.good()[1]], self.body)
        self.assertEqual(r.status, 200)

    def test_a_write_needs_a_length_and_the_length_has_a_cap(self):
        r = send(self.port, 'POST', TODOS, [httpfix.bearer(self.owner)] + self.good())
        self.assertEqual((r.status, r.json()['error']['field']), (411, 'content-length'))
        r = self.write(self.good() + [('Transfer-Encoding', 'chunked')])
        self.assertEqual(r.status, 411)
        for bad in ('abc', '-1', '1.5', '0x10', '1 1', ''):
            with self.subTest(length=bad):
                r = send(self.port, 'POST', TODOS, [httpfix.bearer(self.owner)] + self.good()
                         + [('Content-Length', bad)])
                self.assertEqual((r.status, r.code()), (400, 'invalid'))
        r = send(self.port, 'POST', TODOS, [httpfix.bearer(self.owner)] + self.good()
                 + [('Content-Length', '5'), ('Content-Length', '5')], b'{}   ')
        self.assertEqual(r.status, 411, 'a doubled Content-Length was let through')

    def test_a_body_over_the_cap_is_refused_unread(self):
        lis = self.listener(max_body=64)
        head = [httpfix.bearer(self.owner)] + httpfix.write_headers(lis.port)
        ok = json.dumps({'title': 't' * (64 - len(json.dumps({'title': ''})))}).encode('utf-8')
        self.assertEqual(len(ok), 64)
        self.assertEqual(send(lis.port, 'POST', TODOS, head, ok).status, 200)
        before = self.store.revision
        # the length alone refuses it: no body is sent, and the answer does not wait for one
        r = send(lis.port, 'POST', TODOS, head + [('Content-Length', '65')])
        self.assertEqual((r.status, r.code()), (413, 'invalid'))
        r = send(lis.port, 'POST', TODOS, head + [('Content-Length', '9' * 12)])
        self.assertEqual(r.status, 413)
        self.assertEqual(self.store.revision, before)
        self.assertEqual(httpd.MAX_BODY, 1 << 20)
        self.assertEqual(self.lis.max_body, httpd.MAX_BODY)

    def test_a_body_shorter_than_its_length_is_refused(self):
        head = ('POST %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n'
                'Content-Type: application/json\r\nOrigin: http://127.0.0.1:%d\r\n'
                'Content-Length: 40\r\n\r\n' % (TODOS, self.port, self.owner, self.port))
        before = self.store.revision
        answer = httpfix.raw(self.port, head.encode('ascii') + b'{"title":')
        self.assertTrue(answer.startswith(b'HTTP/1.1 400 '), answer[:40])
        self.assertIn(b'"field":"body"', answer)
        self.assertEqual(self.store.revision, before)

    def test_a_body_that_is_not_json_is_refused(self):
        deep = b'{"a":' * 50000 + b'1' + b'}' * 50000
        for body in (b'{not json', b'\xff\xfe{}', b'{"title": "t"} trailing', b'[' * 200000,
                     deep, b'{"title": NaN}', b'{"title": "t", "n": -Infinity}'):
            with self.subTest(body=body[:20]):
                r = self.write(self.good(), body)
                self.assertEqual((r.status, r.code()), (400, 'invalid'))
                field = r.json()['error']['field']      # a stack that holds 50000 levels (Linux) parses the deep
                self.assertIn(field, ('body', 'a') if body is deep else ('body',))   # body; the route refuses its shape
        self.assertEqual(self.errors(), [])

    def test_an_empty_body_is_no_body(self):
        tid = self.write(self.good()).json()['id']
        for body in (b'', b'  \r\n '):
            with self.subTest(body=body):
                r = send(self.port, 'POST', '%s/%s/ack' % (TODOS, tid),
                         httpfix.write_headers(self.port, self.agent), body)
                self.assertEqual(r.status, 200)

    def test_a_json_body_the_api_refuses_is_the_apis_refusal(self):
        for body in (b'[1]', b'"text"', b'7', b'{"nope": 1}'):
            with self.subTest(body=body):
                r = self.write(self.good(), body)
                self.assertEqual((r.status, r.code()), (400, 'invalid'))

    def test_a_refused_write_is_answered_even_when_its_body_was_never_read(self):
        # refused by the host rule, before the body: the refusal still arrives whole
        big = b'{"title": "' + b't' * 200000 + b'"}'
        for _ in range(5):
            r = self.write(self.good(), big, host='evil.example')
            self.assertEqual((r.status, r.json()['error']['field']), (403, 'host'))
        # and so does a refusal for a body over the cap that was sent all the same
        lis = self.listener(max_body=64)
        for _ in range(5):
            r = send(lis.port, 'POST', TODOS, httpfix.write_headers(lis.port, self.owner), big)
            self.assertEqual(r.status, 413)
        self.assertEqual(self.errors(), [])


# ------------------------------------------------------------------ the api behind it
class ApiCase(httpfix.ListenerCase):
    def test_every_route_answers_its_role_and_never_a_500(self):
        git = TempRepo()                # the checkout POST /approvals reads its bases from
        self.addCleanup(git.cleanup)
        temp_home(self)                 # GET settings reads local.json's crossover mode
        # `kit`: the one session key, and the coordinator of the approvals' repository
        a = api.Api(self.store, views=httpfix.Views(), clock=httpfix.CLOCK,
                    session_keys=lambda: {'kit'}, repo_name=lambda r: 'kit',
                    coordinators=dict,
                    approval_key=lambda: roles.KEY, checkout=lambda r: git.root,
                    lock=roles.LockDoor(),
                    schedule_repos=lambda: [('r', git.root, 'r')],
                    tick_seen=lambda: None, tick_state=lambda: {},
                    coordinator_entries=lambda: [('kit', {'repo': 'r', 'agent': True})],
                    processes=list, launcher_accounts=lambda: list(roles.ACCOUNTS),
                    # the branch a skill edit's done names holds its text
                    kit_blob=lambda branch, skill: (roles.skilledits.source_path(skill), roles.skilledits.git_blob(
                        roles.SKILL_EDIT.encode('utf-8'))),
                    reviewers=roles.roster(tempfile.mkdtemp(dir=self.root)))
        a.coord_start = roles.queued     # serve.build sets it from the restart job
        lis = self.listener(a)
        for route in api.ROUTES:
            for role, token in ((OWNER, self.owner), (AGENT, self.agent)):
                seed, body, query = roles.row(route, role)
                if roles.key(route) == ('POST', '/approvals'):
                    body = dict(body, head=git.initial)
                with self.subTest(route=route.method + ' ' + route.pattern, role=role):
                    doc_id = seed(self.store) if seed else 'X-1'
                    path = roles.path(route, doc_id)
                    if query:
                        path += '?' + '&'.join('%s=%s' % kv for kv in sorted(query.items()))
                    if route.method == 'POST':
                        r = post(lis.port, path, body, token)
                    else:
                        r = get(lis.port, path, token)
                    if roles.allowed(route, role):     # the local listener: never strong
                        self.assertEqual((r.status, r.json().get('error')), (200, None))
                    else:
                        self.assertEqual((r.status, r.code()), (403, 'forbidden'))
                    self.assertIn('revision', r.json())
        self.assertEqual(self.errors(), [])

    def test_no_route_answers_a_caller_without_a_credential(self):
        lis = self.listener()
        before = self.store.snapshot()
        for route in api.ROUTES:
            with self.subTest(route=route.method + ' ' + route.pattern):
                path = roles.path(route, 'X-1')
                r = post(lis.port, path, {}) if route.method == 'POST' else get(lis.port, path)
                self.assertEqual((r.status, r.code()), (403, 'forbidden'))
        self.assertEqual(self.store.snapshot(), before)

    def test_a_missing_view_is_unavailable_never_a_500(self):
        lis = self.listener(api.Api(self.store, views=None, clock=httpfix.CLOCK,
                                    schedule_repos=lambda: [], tick_seen=lambda: None,
                                    tick_state=lambda: {}))
        for name in api.VIEWS:
            with self.subTest(view=name):
                r = get(lis.port, '%s/%s' % (BASE, name), self.agent)
                self.assertEqual((r.status, r.code()), (503, 'unavailable'))
                self.assertEqual(r.json()['error']['field'], 'views')
        snap = get(lis.port, BASE + '/snapshot', self.owner)
        self.assertEqual(snap.status, 200)
        self.assertEqual(sorted(snap.json()['unavailable']), sorted(api.VIEWS))
        health = get(lis.port, HEALTH, self.agent)
        self.assertEqual(health.status, 200)
        self.assertEqual(list(health.json()['unavailable']), ['health'])
        self.assertEqual(self.errors(), [])

    def test_a_view_that_raises_is_unavailable_never_a_500(self):
        class Raising(httpfix.Views):
            def backlog(self, repo='', state='', fresh=False):
                raise OSError('cannot read D:\\secret\\place')
        lis = self.listener(api.Api(self.store, views=Raising(), clock=httpfix.CLOCK,
                                    schedule_repos=lambda: [], tick_seen=lambda: None,
                                    tick_state=lambda: {}))
        r = get(lis.port, BASE + '/backlog', self.owner)
        self.assertEqual((r.status, r.code()), (503, 'unavailable'))
        self.assertNotIn(b'secret', r.body)

    def test_a_closed_store_is_a_503(self):
        lis = self.listener()
        self.store.close()
        r = get(lis.port, BASE + '/todos', self.agent)
        self.assertEqual((r.status, r.code()), (503, 'store'))
        self.assertEqual(self.errors(), [])

    def test_unknown_paths_and_head(self):
        lis = self.listener()
        for path in (BASE + '/nothing', BASE, '/api', '/api/', '/api/v2/health', '/nothing',
                     BASE + '/health/'):
            with self.subTest(path=path):
                r = get(lis.port, path, self.owner)
                self.assertEqual((r.status, r.code()), (404, 'not_found'))
        r = send(lis.port, 'HEAD', HEALTH, [httpfix.bearer(self.owner)])
        self.assertEqual((r.status, r.body), (404, b''))
        self.assertNotEqual(r.header('Content-Length'), ['0'])

    def test_too_many_query_fields_are_refused(self):
        lis = self.listener()
        many = '&'.join('a%d=1' % i for i in range(httpd.MAX_QUERY_FIELDS + 1))
        r = get(lis.port, HEALTH + '?' + many, self.owner)
        self.assertEqual((r.status, r.json()['error']['field']), (400, 'query'))

    def test_an_exception_becomes_a_fixed_500_and_a_log_line(self):
        lis = self.listener(Broken(), routes={
            ('GET', '/wrong'): lambda request: 'not a response',
            ('GET', '/raises'): lambda request: 1 // 0})
        for path in (HEALTH, '/wrong', '/raises'):
            with self.subTest(path=path):
                del self.lines[:]
                r = get(lis.port, path, self.owner)
                self.assertEqual(r.status, 500)
                self.assertEqual(r.json(), api.error_body('internal', httpd.INTERNAL))
                for word in (b'Traceback', b'secret', b'boom', b'File ', b'.py', b'Error'):
                    self.assertNotIn(word, r.body)
                self.assertEqual(len(self.errors()), 1)
                self.assertIn('Traceback', self.errors()[0])

    def test_an_error_the_real_api_did_not_expect_is_the_fixed_500_for_the_owner_too(self):
        lis = self.listener()
        place = os.path.join(self.store.root, 'a-folder-on-this-machine')

        def docs(coll):
            raise OSError('cannot read %s' % place)
        self.store.docs = docs
        for role, token in ((OWNER, self.owner), (AGENT, self.agent)):
            with self.subTest(role=role):
                del self.lines[:]
                r = get(lis.port, BASE + '/questions', token)
                self.assertEqual(r.status, 500)
                self.assertEqual(r.json(), api.error_body('internal', httpd.INTERNAL))
                for word in (b'a-folder-on-this-machine', b'OSError', b'Traceback', b'cannot read',
                             os.path.basename(self.root).encode('ascii')):
                    self.assertNotIn(word, r.body)
                # the cause is in the log, once
                self.assertEqual(len(self.errors()), 1)
                for word in ('GET %s/questions failed' % BASE, 'Traceback', 'OSError',
                             'a-folder-on-this-machine'):
                    self.assertIn(word, self.errors()[0])
        # the Api's own refusals are still the Api's answer, and no error line
        del self.lines[:]
        r = get(lis.port, BASE + '/questions')
        self.assertEqual((r.status, r.code()), (403, 'forbidden'))
        self.assertIn('revision', r.json())
        self.assertEqual(self.errors(), [])

    def test_the_api_is_asked_to_raise_what_it_did_not_expect(self):
        rec = Recorder()
        lis = self.listener(rec)
        self.assertEqual(get(lis.port, HEALTH, self.owner).status, 200)
        self.assertEqual(post(lis.port, TODOS, {'title': 't'}, self.agent).status, 200)
        self.assertEqual(rec.raised, [True, True])

    def test_a_request_http_server_cannot_read_gets_the_fixed_answer(self):
        rec = Recorder()
        lis = self.listener(rec)
        for data in (b'GARBAGE\r\n\r\n', b'GET / HTTP/9.9\r\n\r\n', b'GET /\r\n\r\n',
                     b'GET /' + b'a' * 70000 + b' HTTP/1.1\r\n\r\n',
                     b'GET / HTTP/1.1\r\n' + b'X-H: 1\r\n' * 200 + b'\r\n'):
            with self.subTest(data=data[:24]):
                answer = httpfix.raw(lis.port, data)
                self.assertIn(b'"ok":false', answer)
                for word in (b'Traceback', b'Python', b'BaseHTTP', b'<html'):
                    self.assertNotIn(word, answer)
        self.assertEqual(rec.calls, [])
        self.assertEqual(self.errors(), [])


# ------------------------------------------------------------------ closing
class CloseCase(httpfix.ListenerCase):
    def test_a_connection_with_no_request_does_not_keep_a_closing_listener(self):
        lis = self.listener()
        s = self.connect(lis)                   # a browser's spare connection: it sends nothing
        self.assertTrue(lis.await_idle(1, TIMEOUT))
        self.assertFalse(lis.join(0))
        self.assertTrue(lis.drain(0), 'a connection with no request counted as one in flight')
        lis.close_door()
        self.assertTrue(lis.join(TIMEOUT), 'an idle connection outlived the closed door')
        self.assertEqual(s.recv(100), b'')      # closed, with nothing said
        self.assertFalse(lis.await_idle(1, 0))
        self.assertEqual(self.errors(), [])

    def test_a_write_still_arriving_when_the_door_closes_is_refused_and_writes_nothing(self):
        lis = self.listener()
        before = self.store.revision
        self.assertFalse(lis.closing)
        s = self.connect(lis)
        s.sendall(httpfix.write_head(lis.port, self.owner, 40) + b'{"title":')
        self.assertTrue(lis.await_reads(1, TIMEOUT))
        self.assertFalse(lis.drain(0))
        lis.close_door()
        self.assertTrue(lis.drain(TIMEOUT), 'a body that never came kept the drain waiting')
        answer = httpfix.read_all(s)
        self.assertTrue(answer.startswith(b'HTTP/1.1 503 '), answer[:40])
        self.assertIn(httpd.CLOSING.encode('ascii'), answer)
        self.assertIn(b'"code":"store"', answer)
        s.close()
        self.assertTrue(lis.join(TIMEOUT))
        self.assertFalse(lis.await_reads(1, 0))
        self.assertEqual(self.store.revision, before)
        self.assertEqual(self.errors(), [])

    def test_a_request_that_arrived_before_the_door_closed_is_still_answered(self):
        held, go = threading.Event(), threading.Event()
        creds = auth.Credentials(self.tokens)

        def gate(request):
            held.set()
            go.wait(TIMEOUT)
            return creds.role_for(request.headers)
        lis = self.listener(gate=gate)
        got = []
        t = threading.Thread(target=lambda: got.append(get(lis.port, HEALTH, self.agent)))
        t.start()
        self.addCleanup(t.join, TIMEOUT)
        self.addCleanup(go.set)
        self.assertTrue(held.wait(TIMEOUT))
        lis.close_door()
        self.assertFalse(lis.drain(0))
        go.set()
        self.assertTrue(lis.drain(TIMEOUT))
        t.join(TIMEOUT)
        self.assertEqual([r.status for r in got], [200])


# ------------------------------------------------------------------ streams
class StreamFile(object):
    """A file a stream_response sends: records each read's size and whether it was closed. With
    `hold`, every read after the first waits for it, and `reading` is set at that wait.
    `on_close` is called as it closes, and `shut` is set after."""

    def __init__(self, data, hold=None, on_close=None):
        self.data = io.BytesIO(data)
        self.asked = []
        self.closed = False
        self.hold = hold
        self.reading = threading.Event()
        self.on_close = on_close
        self.shut = threading.Event()

    def read(self, n=-1):
        self.asked.append(n)
        if self.hold is not None and len(self.asked) > 1:
            self.reading.set()
            self.hold.wait(TIMEOUT)
        return self.data.read(n)

    def close(self):
        if self.on_close is not None:
            self.on_close()
        self.closed = True
        self.shut.set()


def waiting(sock):
    """How many bytes wait unread on `sock` now, read without taking them and without waiting."""
    if not select.select([sock], [], [], 0)[0]:
        return 0
    return len(sock.recv(1 << 16, socket.MSG_PEEK))


class StreamCase(httpfix.ListenerCase):
    def serve(self, file, size):
        route = lambda request: httpd.stream_response(          # noqa: E731
            file, size, 'application/octet-stream', (('Content-Disposition', 'attachment'),))
        return self.listener(gate=lambda request: None,
                             routes={('GET', '/file'): route, ('HEAD', '/file'): route})

    def test_a_stream_arrives_whole_with_its_length_in_chunk_reads_and_its_file_closed(self):
        data = os.urandom(3 * httpd.STREAM_CHUNK + 17)
        f = StreamFile(data)
        lis = self.serve(f, len(data))
        r = send(lis.port, 'GET', '/file', [('Accept-Encoding', 'gzip')])
        self.assertEqual((r.status, r.body), (200, data))
        self.assertEqual(r.header('Content-Length'), [str(len(data))])
        self.assertEqual(r.header('Content-Type'), ['application/octet-stream'])
        self.assertEqual(r.header('Content-Disposition'), ['attachment'])
        self.assertEqual(r.header('Content-Encoding'), [])
        self.assertEqual(r.header('X-Content-Type-Options'), ['nosniff'])
        self.assertEqual(set(f.asked), {httpd.STREAM_CHUNK})
        self.assertTrue(f.closed)
        self.assertEqual(self.errors(), [])

    def test_head_sends_no_body_and_still_closes_the_file(self):
        f = StreamFile(b'x' * 100)
        lis = self.serve(f, 100)
        r = send(lis.port, 'HEAD', '/file')
        self.assertEqual((r.status, r.body, r.header('Content-Length')), (200, b'', ['100']))
        self.assertEqual((f.asked, f.closed), ([], True))

    def test_the_file_is_closed_before_the_client_can_have_its_whole_answer(self):
        # the client reads nothing until the file is closed; what waits for it then is all the
        # listener had sent by that time, and it must fall short of the whole answer
        for method in ('HEAD', 'GET'):
            with self.subTest(method=method):
                client, sent = [], []
                f = StreamFile(b'z' * 100, on_close=lambda: sent.append(waiting(client[0])))
                lis = self.serve(f, 100)
                client.append(self.connect(lis))
                client[0].sendall(b'%s /file HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n'
                                  % (method.encode('ascii'), lis.port))
                self.assertTrue(f.shut.wait(TIMEOUT))
                answer = httpfix.read_all(client[0])
                self.assertEqual(len(answer.partition(b'\r\n\r\n')[2]),
                                 0 if method == 'HEAD' else 100)
                self.assertEqual(len(sent), 1)
                self.assertLess(sent[0], len(answer), 'the whole answer went before the close')

    def test_a_file_that_runs_short_ends_the_answer_with_an_error_line(self):
        f = StreamFile(b'x' * 10)
        lis = self.serve(f, 50)
        s = self.connect(lis)
        s.sendall(b'GET /file HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n' % lis.port)
        answer = httpfix.read_all(s)
        self.assertTrue(answer.startswith(b'HTTP/1.1 200 '), answer[:40])
        self.assertEqual(answer.split(b'\r\n\r\n', 1)[1], b'x' * 10)
        self.assertTrue(f.closed)
        self.assertEqual(len(self.errors()), 1, self.errors())

    def test_a_stream_does_not_hold_the_drain_and_a_closed_door_stops_it(self):
        hold = threading.Event()
        self.addCleanup(hold.set)
        size = 10 * httpd.STREAM_CHUNK
        f = StreamFile(b'y' * size, hold)
        lis = self.serve(f, size)
        s = self.connect(lis)
        s.sendall(b'GET /file HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n' % lis.port)
        self.assertTrue(lis.await_streams(1, TIMEOUT))
        self.assertTrue(f.reading.wait(TIMEOUT))
        self.assertTrue(lis.drain(0), 'a stream being sent held the drain')
        lis.close_door()
        hold.set()
        answer = httpfix.read_all(s)
        head, _, body = answer.partition(b'\r\n\r\n')
        self.assertIn(b'Content-Length: %d' % size, head)
        self.assertEqual(len(body), 2 * httpd.STREAM_CHUNK)    # the read under way, then none
        self.assertTrue(lis.join(TIMEOUT))
        self.assertTrue(f.closed)
        self.assertFalse(lis.await_streams(1, 0))


# ------------------------------------------------------------------ the limits
class LimitCase(httpfix.ListenerCase):
    def unread(self, lis):
        """A connection whose request was answered before its body came (the host rule refuses
        it): the answer was read to its end and the connection is still open."""
        s = self.connect(lis)
        s.sendall(('POST %s HTTP/1.1\r\nHost: evil.example\r\nContent-Length: 10\r\n\r\n'
                   % TODOS).encode('ascii'))
        answer = httpfix.read_all(s)
        self.assertTrue(answer.startswith(b'HTTP/1.1 403 '), answer[:40])
        return s

    def test_a_connection_past_the_cap_is_closed_unanswered(self):
        rec = Recorder()
        lis = self.listener(rec, max_connections=1)
        first = self.connect(lis)
        self.assertTrue(lis.await_idle(1, TIMEOUT))
        second = self.connect(lis)
        self.assertEqual(second.recv(100), b'')         # closed, and nothing said
        self.assertEqual(httpfix.http_threads().count('hub-http'), 1)
        self.assertFalse(lis.await_idle(2, 0))
        first.close()
        self.assertTrue(lis.join(TIMEOUT))
        # the slot is free again
        self.assertEqual(get(lis.port, HEALTH, self.owner).status, 200)
        self.assertEqual(len(rec.calls), 1)
        self.assertEqual(httpd.MAX_CONNECTIONS, 128)
        self.assertEqual(self.listener(start=False).max_connections, httpd.MAX_CONNECTIONS)

    def test_a_wait_that_raises_gives_its_slot_back(self):
        lis = self.listener(Broken(), max_waits=1)
        for _ in range(3):
            r = get(lis.port, BASE + '/wait?since=0', self.agent)
            self.assertEqual(r.status, 500)     # never the 429 of a slot that was kept
            self.assertEqual(lis.waiting, 0)
        self.assertEqual(len(self.errors()), 3)

    @windows_only('SO_EXCLUSIVEADDRUSE is Windows only')
    def test_the_port_is_bound_exclusively_and_no_resolver_is_asked(self):
        with mock.patch.object(socket, 'getfqdn',
                               side_effect=AssertionError('the resolver was asked')):
            lis = self.listener(start=False)
        self.assertEqual(lis._server.server_name, httpd.LOOPBACK)
        self.assertEqual(lis._server.server_port, lis.port)
        sock = lis._server.socket
        self.assertEqual(sock.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE), 1)
        self.assertEqual(sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR), 0)

    def test_on_linux_the_port_is_bound_with_reuse_address_and_on_windows_not(self):
        for name, reuse in (('linux', 1), ('windows', 0)):
            with self.subTest(platform=name):
                with mock.patch.object(kitplatform, 'NAME', name):
                    lis = self.listener(start=False)
                sock = lis._server.socket
                self.assertEqual(sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR), reuse)
                exclusive = getattr(socket, 'SO_EXCLUSIVEADDRUSE', None)
                if exclusive is not None:
                    self.assertEqual(sock.getsockopt(socket.SOL_SOCKET, exclusive), 1 - reuse)

    @posix_only('the listener sets SO_REUSEADDR on Linux only')
    def test_on_linux_a_restart_binds_its_port_again_at_once(self):
        lis = self.listener()
        port = lis.port
        # one request, read until the listener closes, so the listener's side is the one that
        # closed first and keeps the connection in TIME_WAIT (no abort_on_close here)
        s = socket.create_connection((httpd.LOOPBACK, port), timeout=TIMEOUT)
        try:
            s.sendall(('GET %s HTTP/1.1\r\nHost: %s:%d\r\n\r\n'
                       % (HEALTH, httpd.LOOPBACK, port)).encode('ascii'))
            self.assertTrue(httpfix.read_all(s).startswith(b'HTTP/1.1 '))
        finally:
            s.close()
        self.assertTrue(lis.stop(TIMEOUT))
        again = httpd.Listener((httpd.LOOPBACK, port), self.api, None)
        self.addCleanup(again.stop, TIMEOUT)
        self.assertEqual(again.port, port)
        with self.assertRaises(httpd.BindRefused):     # a port in LISTEN is still refused
            httpd.Listener((httpd.LOOPBACK, port), self.api, None)

    def test_a_silent_connection_and_a_stalled_body_end_at_the_socket_timeout(self):
        self.assertEqual((httpd._Handler.timeout, httpd.SOCKET_TIMEOUT_S), (30, 30))
        with mock.patch.object(httpd._Handler, 'timeout', 1):
            lis = self.listener()
            s = self.connect(lis)
            self.assertEqual(s.recv(100), b'')          # dropped, the door still open
            self.assertTrue(lis.join(TIMEOUT))
            before = self.store.revision
            s = self.connect(lis)
            s.sendall(httpfix.write_head(lis.port, self.owner, 40) + b'{"title":')
            answer = httpfix.read_all(s)                # the client never closed its side
            self.assertTrue(answer.startswith(b'HTTP/1.1 400 '), answer[:40])
            self.assertIn(b'"field":"body"', answer)
            s.close()
            self.assertTrue(lis.join(TIMEOUT))
        self.assertFalse(lis.closing)
        self.assertEqual(self.store.revision, before)
        self.assertEqual(self.errors(), [])

    def test_the_reading_away_after_an_early_answer_ends_at_its_byte_cap(self):
        with mock.patch.object(httpd, 'LINGER_S', 3600), mock.patch.object(httpd, 'LINGER_BYTES', 4):
            lis = self.listener()
            s = self.unread(lis)
            self.assertFalse(lis.join(0))               # still reading away what may come
            s.sendall(b'0123456789')
            self.assertTrue(lis.join(TIMEOUT), 'more than the cap was read away')
        self.assertEqual(self.errors(), [])

    def test_the_reading_away_after_an_early_answer_ends_at_its_time_limit(self):
        self.assertEqual((httpd.LINGER_S, httpd.LINGER_BYTES), (2, 4 << 20))
        with mock.patch.object(httpd, 'LINGER_S', 0.05):
            lis = self.listener()
            self.unread(lis)                            # silent, and still connected
            self.assertTrue(lis.join(TIMEOUT), 'a silent client kept its handler')
        self.assertEqual(self.errors(), [])


# ------------------------------------------------------------------ pairing
class PairCase(httpfix.ListenerCase):
    def test_only_the_owner_gets_a_pairing_link(self):
        lis = self.listener()
        for token in (None, self.agent, 'x' * 43):
            with self.subTest(token=token):
                r = post(lis.port, httpd.PAIR_ROUTE, None, token)
                self.assertEqual((r.status, r.code()), (403, 'forbidden'))
                self.assertNotIn(b'code=', r.body)
        r = post(lis.port, httpd.PAIR_ROUTE, None, self.owner)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()['ttl'], auth.PAIR_TTL_S)
        self.assertTrue(r.json()['path'].startswith(httpd.PAIR_PATH + '?code='))
        # a GET, or a write without the write headers, makes no link
        self.assertEqual(get(lis.port, httpd.PAIR_ROUTE, self.owner).status, 404)
        r = send(lis.port, 'POST', httpd.PAIR_ROUTE, [httpfix.bearer(self.owner),
                                                     ('Content-Type', 'application/json')], b'')
        self.assertEqual(r.status, 403)

    def test_a_link_pairs_one_browser_once(self):
        lis = self.listener()
        path = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        r = get(lis.port, path)
        self.assertEqual(r.status, 303)
        self.assertEqual(r.header('Location'), ['/'])
        cookies = r.header('Set-Cookie')
        self.assertEqual(len(cookies), 1)
        name, _, value = cookies[0].split(';')[0].partition('=')
        self.assertEqual(name, auth.cookie_name(lis.port))
        self.assertEqual(cookies[0], auth.cookie_header(value, lis.port))
        self.assertIn('HttpOnly', cookies[0])
        self.assertIn('SameSite=Strict', cookies[0])
        # the cookie is the owner
        r = get(lis.port, HEALTH, headers=[('Cookie', 'other=1; %s=%s' % (name, value))])
        self.assertEqual(r.status, 200)
        self.assertIn('store', r.json())
        r = get(lis.port, HEALTH, headers=[('Cookie', 'other=1'),
                                           ('Cookie', '%s=%s' % (name, value))])
        self.assertEqual(r.status, 200, 'the cookie in a second Cookie header was not read')
        # the link is spent
        again = get(lis.port, path)
        self.assertEqual((again.status, again.code()), (403, 'forbidden'))
        self.assertEqual(again.header('Set-Cookie'), [])
        for bad in (httpd.PAIR_PATH, httpd.PAIR_PATH + '?code=', httpd.PAIR_PATH + '?code=nope',
                    httpd.PAIR_PATH + '?other=' + value):
            with self.subTest(path=bad):
                r = get(lis.port, bad)
                self.assertEqual((r.status, r.header('Set-Cookie')), (403, []))
        # another listener's cookie name is not this one's
        r = get(lis.port, HEALTH, headers=[('Cookie', '%s=%s' % (auth.cookie_name(1), value))])
        self.assertEqual(r.status, 403)

    def test_a_session_cookie_alone_gets_no_pairing_link(self):
        lis = self.listener()
        path = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        cookie = ('Cookie', get(lis.port, path).header('Set-Cookie')[0].split(';')[0])
        # the session is the owner's everywhere else
        self.assertIn('store', get(lis.port, HEALTH, headers=[cookie]).json())
        r = post(lis.port, httpd.PAIR_ROUTE, None, headers=[cookie])
        self.assertEqual((r.status, r.code()), (403, 'forbidden'))
        self.assertEqual(r.json()['error']['field'], 'role')
        self.assertNotIn(b'code=', r.body)
        # nor with a token that is not the owner's beside it
        for token in (self.agent, 'x' * 43):
            with self.subTest(token=token):
                r = post(lis.port, httpd.PAIR_ROUTE, None, token, headers=[cookie])
                self.assertEqual((r.status, r.code()), (403, 'forbidden'))
                self.assertNotIn(b'code=', r.body)
        # the owner's token still pairs, with the cookie beside it or without
        r = post(lis.port, httpd.PAIR_ROUTE, None, self.owner, headers=[cookie])
        self.assertEqual(r.status, 200, r.body)
        self.assertTrue(r.json()['path'].startswith(httpd.PAIR_PATH + '?code='))

    def test_a_session_gets_no_link_through_a_header_that_is_not_the_owners_bearer(self):
        lis = self.listener()
        path = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        name, _, value = get(lis.port, path).header('Set-Cookie')[0].split(';')[0].partition('=')
        session = ('Cookie', '%s=%s' % (name, value))
        self.assertIn('store', get(lis.port, HEALTH, headers=[session]).json())
        refused = (
            ('an empty Authorization', [session, ('Authorization', '')]),
            ('the Authorization header twice', [session, httpfix.bearer(self.owner),
                                                httpfix.bearer(self.owner)]),
            ('a Basic scheme', [session, ('Authorization', 'Basic ' + self.owner)]),
            ('a Token scheme', [session, ('Authorization', 'Token ' + self.owner)]),
            ('no scheme', [session, ('Authorization', self.owner)]),
            ("the owner's token as the session cookie", [('Cookie', '%s=%s' % (name, self.owner))]),
            ("the owner's token in a cookie beside the session",
             [('Cookie', '%s=%s; token=%s' % (name, value, self.owner))]),
            ("the owner's token in a second Cookie header",
             [session, ('Cookie', 'Authorization=Bearer %s' % self.owner)]),
        )
        for what, headers in refused:
            with self.subTest(what=what):
                r = post(lis.port, httpd.PAIR_ROUTE, None, headers=headers)
                self.assertEqual((r.status, r.code()), (403, 'forbidden'), r.body)
                self.assertNotIn(b'code=', r.body)
                self.assertNotIn(b'"path"', r.body)
        # the owner's bearer is read whatever the case of its name and scheme and the spaces
        # round it, with the session beside it or without
        odd = ('aUtHoRiZaTiOn', '  bEaReR    %s  ' % self.owner)
        for what, headers in (('beside the session', [session, odd]), ('alone', [odd])):
            with self.subTest(what=what):
                r = post(lis.port, httpd.PAIR_ROUTE, None, headers=headers)
                self.assertEqual(r.status, 200, r.body)
                self.assertTrue(r.json()['path'].startswith(httpd.PAIR_PATH + '?code='))

    def test_a_listener_given_no_pairing_routes_pairs_nobody(self):
        lis = self.listener(routes={})
        r = post(lis.port, httpd.PAIR_ROUTE, None, self.owner)
        self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertEqual(get(lis.port, httpd.PAIR_PATH + '?code=x').status, 404)
        self.assertEqual(post(lis.port, httpd.UNPAIR_ROUTE, None, self.owner).status, 404)


class StopRouteCase(httpfix.ListenerCase):
    """httpd.stop_route: the owner's Bearer token alone asks the server to stop, and the route
    only calls the function it was given."""
    IDENTITY = {'pid': 4242, 'ctime': 133000000000000000}

    def stoppable(self):
        """A started listener with the pairing routes and the stop route; the list that grows by
        one each time the route asks the server to stop."""
        asked = []
        lis = self.listener(start=False)
        lis.routes.update(httpd.stop_route(lis.creds, lambda: asked.append(True),
                                           dict(self.IDENTITY)))
        self.assertTrue(lis.start())
        return lis, asked

    def paired(self, lis):
        path = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        return ('Cookie', get(lis.port, path).header('Set-Cookie')[0].split(';')[0])

    def test_only_the_owners_token_asks_the_server_to_stop(self):
        lis, asked = self.stoppable()
        session = self.paired(lis)
        self.assertEqual(get(lis.port, HEALTH, headers=[session]).status, 200)
        refused = (('no credential', None, []), ('the agent', self.agent, []),
                   ('a token that is no role', 'x' * 43, []),
                   ('a browser session', None, [session]),
                   ('the agent beside a session', self.agent, [session]),
                   ("the owner's token as the session cookie", None,
                    [('Cookie', '%s=%s' % (auth.cookie_name(lis.port), self.owner))]),
                   ('a Basic scheme', None, [('Authorization', 'Basic ' + self.owner)]))
        for what, token, headers in refused:
            with self.subTest(what=what):
                r = post(lis.port, httpd.STOP_ROUTE, None, token, headers=headers)
                self.assertEqual((r.status, r.code()), (403, 'forbidden'), r.body)
                self.assertEqual(r.json()['error']['field'], 'role')
                self.assertNotIn(b'pid', r.body)
        # a GET, or a POST without the write headers, asks nothing
        self.assertEqual(get(lis.port, httpd.STOP_ROUTE, self.owner).status, 404)
        r = send(lis.port, 'POST', httpd.STOP_ROUTE, [httpfix.bearer(self.owner),
                                                     ('Content-Type', 'application/json')], b'')
        self.assertEqual(r.status, 403)
        r = send(lis.port, 'POST', httpd.STOP_ROUTE,
                 [httpfix.bearer(self.owner), ('Origin', 'http://127.0.0.1:%d' % lis.port)], b'')
        self.assertEqual(r.status, 415)
        r = send(lis.port, 'POST', httpd.STOP_ROUTE,
                 httpfix.write_headers(lis.port, self.owner, host='evil.example:%d' % lis.port),
                 b'', host='evil.example:%d' % lis.port)
        self.assertEqual(r.status, 403)
        self.assertEqual(asked, [])
        # the owner's token, with the session beside it or without
        for headers in ([session], []):
            r = post(lis.port, httpd.STOP_ROUTE, None, self.owner, headers=headers)
            self.assertEqual(r.status, 200, r.body)
            self.assertEqual(r.json(), {'ok': True, 'stopping': True, 'pid': 4242,
                                        'ctime': 133000000000000000})
        self.assertEqual(asked, [True, True])
        # the route only asked: the listener still serves
        self.assertEqual(get(lis.port, HEALTH, self.owner).status, 200)

    def test_a_listener_given_no_stop_route_stops_nothing(self):
        lis = self.listener()
        r = post(lis.port, httpd.STOP_ROUTE, None, self.owner)
        self.assertEqual((r.status, r.code()), (404, 'not_found'))


class Clock(object):
    """A wall clock a test moves."""

    def __init__(self, now=1700000000.0):
        self.now = now

    def __call__(self):
        return self.now


class SessionCase(httpfix.ListenerCase):
    def paired(self, lis):
        """A browser paired on `lis`: its Cookie header and its session value."""
        path = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        name, _, value = get(lis.port, path).header('Set-Cookie')[0].split(';')[0].partition('=')
        return ('Cookie', '%s=%s' % (name, value)), value

    def clocked(self, clock):
        """A started listener whose credentials read `clock`."""
        lis = self.listener(gate=None, start=False)
        lis.creds = auth.Credentials(self.tokens, clock=clock, port=lis.port)
        lis.gate = httpd.local_gate(lis.creds)
        lis.routes.update(httpd.pair_routes(lis.creds))
        self.assertTrue(lis.start())
        return lis

    def test_only_the_owners_token_unpairs_and_it_ends_every_browser(self):
        lis = self.listener()
        cookie, _ = self.paired(lis)
        other, _ = self.paired(lis)
        waiting = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        refused = (('no credential', None, []), ('the agent', self.agent, []),
                   ('a token that is no role', 'x' * 43, []),
                   ('a browser session', None, [cookie]),
                   ('the agent beside a session', self.agent, [cookie]))
        for what, token, headers in refused:
            with self.subTest(what=what):
                r = post(lis.port, httpd.UNPAIR_ROUTE, None, token, headers=headers)
                self.assertEqual((r.status, r.code()), (403, 'forbidden'), r.body)
                self.assertEqual(r.json()['error']['field'], 'role')
        # nothing was ended by a refusal
        self.assertEqual(get(lis.port, HEALTH, headers=[cookie]).status, 200)
        # a GET is no unpairing
        self.assertEqual(get(lis.port, httpd.UNPAIR_ROUTE, self.owner).status, 404)
        self.assertEqual(get(lis.port, HEALTH, headers=[other]).status, 200)
        r = post(lis.port, httpd.UNPAIR_ROUTE, None, self.owner)
        self.assertEqual(r.status, 200, r.body)
        self.assertIs(r.json()['ok'], True)
        for c in (cookie, other):
            r = get(lis.port, HEALTH, headers=[c])
            self.assertEqual((r.status, r.code()), (403, 'forbidden'))
        # a link given before the unpairing pairs nobody
        self.assertEqual(get(lis.port, waiting).status, 403)
        # and a new pairing works
        cookie, _ = self.paired(lis)
        self.assertEqual(get(lis.port, HEALTH, headers=[cookie]).status, 200)

    def test_a_session_used_with_less_than_half_its_life_left_is_sent_again(self):
        clock = Clock()
        lis = self.clocked(clock)
        cookie, value = self.paired(lis)
        r = get(lis.port, HEALTH, headers=[cookie])
        self.assertEqual((r.status, r.header('Set-Cookie')), (200, []))
        clock.now += auth.SESSION_TTL_S / 2 - 1
        self.assertEqual(get(lis.port, HEALTH, headers=[cookie]).header('Set-Cookie'), [])
        clock.now += 2
        r = get(lis.port, HEALTH, headers=[cookie])
        self.assertEqual(r.status, 200)
        self.assertEqual(r.header('Set-Cookie'), [auth.cookie_header(value, lis.port)])
        # renewed once: the next request sends nothing
        self.assertEqual(get(lis.port, HEALTH, headers=[cookie]).header('Set-Cookie'), [])
        # past the first expiry the session is still the owner's
        clock.now += auth.SESSION_TTL_S / 2 + 10
        r = get(lis.port, HEALTH, headers=[cookie])
        self.assertEqual(r.status, 200)
        self.assertIn('store', r.json())
        # a renewal rides on any answer, a refused one too
        clock.now += auth.SESSION_TTL_S / 2 + 10
        r = get(lis.port, '/nothing-here', headers=[cookie])
        self.assertEqual(r.status, 404)
        self.assertEqual(r.header('Set-Cookie'), [auth.cookie_header(value, lis.port)])
        # a Bearer request never gets a cookie, and an expired session is no role
        clock.now += auth.SESSION_TTL_S / 2 + 10
        self.assertEqual(get(lis.port, HEALTH, self.owner).header('Set-Cookie'), [])
        clock.now += auth.SESSION_TTL_S
        r = get(lis.port, HEALTH, headers=[cookie])
        self.assertEqual((r.status, r.header('Set-Cookie')), (403, []))

    def test_a_renewal_never_comes_after_the_cookie_of_a_new_pairing(self):
        clock = Clock()
        lis = self.clocked(clock)
        cookie, old = self.paired(lis)
        clock.now += auth.SESSION_TTL_S / 2 + 1
        path = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        r = get(lis.port, path, headers=[cookie])
        self.assertEqual(r.status, 303)
        sent = r.header('Set-Cookie')
        self.assertEqual(len(sent), 2, sent)
        self.assertEqual(sent[0], auth.cookie_header(old, lis.port))
        new = sent[-1].split(';')[0].partition('=')[2]
        self.assertNotEqual(new, old)
        self.assertEqual(sent[-1], auth.cookie_header(new, lis.port))

    def test_no_log_line_holds_a_session(self):
        clock = Clock()
        lis = self.clocked(clock)
        cookie, value = self.paired(lis)
        clock.now += auth.SESSION_TTL_S / 2 + 1
        self.assertEqual(get(lis.port, HEALTH, headers=[cookie]).status, 200)
        post(lis.port, httpd.UNPAIR_ROUTE, None, self.owner)
        self.assertTrue(self.lines)
        for level, text in self.lines:
            self.assertNotIn(value, text)
            self.assertNotIn(self.owner, text)


# ------------------------------------------------------------------ the log
class LogCase(httpfix.ListenerCase):
    def test_a_line_per_request_with_no_secret_in_it(self):
        lis = self.listener()
        path = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        code = path.partition('code=')[2]
        cookie = get(lis.port, path).header('Set-Cookie')[0].split(';')[0]
        value = cookie.partition('=')[2]
        get(lis.port, HEALTH + '?token=' + self.owner, self.agent)
        get(lis.port, HEALTH, headers=[('Cookie', cookie)])
        get(lis.port, '/' + self.owner, self.owner)         # not a secret's place, but logged
        httpfix.raw(lis.port, ('BREW /x\x7fy HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n'
                               'Authorization: Bearer %s\r\n\r\n'
                               % (lis.port, self.owner)).encode('ascii'))
        httpfix.raw(lis.port, b'GARBAGE ' + self.owner.encode('ascii') + b'\r\n\r\n')
        lis.stop(TIMEOUT)
        access = [text for level, text in self.lines if level == 'access']
        self.assertEqual(access[:4], [
            '127.0.0.1 POST %s 200 owner' % httpd.PAIR_ROUTE,
            '127.0.0.1 GET %s 303 -' % httpd.PAIR_PATH,
            '127.0.0.1 GET %s 200 agent' % HEALTH,
            '127.0.0.1 GET %s 200 owner' % HEALTH])
        self.assertEqual(access[5], '127.0.0.1 BREW /x\\x7fy 405 owner')
        self.assertEqual(access[6], '127.0.0.1 - - 400 -')
        self.assertEqual(len(access), 7)
        text = '\n'.join(t for _, t in self.lines)
        for secret in (self.agent, code, value, cookie, 'Bearer', 'Cookie'):
            self.assertNotIn(secret, text)
        # a path is the one place a caller's text is logged: it is cut and has no control byte
        self.assertEqual(text.count(self.owner), 1)
        self.assertEqual(self.errors(), [])

    def test_a_long_path_is_cut_and_a_failing_log_fails_nothing(self):
        def log(level, text):
            self.lines.append((level, text))
            raise RuntimeError('the log broke')
        lis = self.listener(log=log)
        r = get(lis.port, '/' + 'a' * 5000, self.owner)
        self.assertEqual(r.status, 404)
        self.assertLess(len(self.lines[0][1]), 300)

    def slow_lines(self, step, api_=None, paths=(HEALTH,)):
        """The 'slow' lines of a GET of each of `paths` (with a query) on a listener where each
        request takes exactly `step` seconds (StepClock)."""
        with mock.patch.object(httpd, '_clock', StepClock(step)):
            lis = self.listener(api_)
            for path in paths:
                get(lis.port, path + '?q=' + self.owner, self.agent)
            lis.stop(TIMEOUT)           # every handler has ended: its line is written
        return [text for level, text in self.lines if level == 'slow']

    def test_a_slow_request_is_one_line_with_its_time_and_no_query(self):
        self.assertEqual(self.slow_lines(httpd.SLOW_S + 1, paths=(HEALTH, HEALTH)),
                         ['slow GET %s %.2fs' % (HEALTH, httpd.SLOW_S + 1)] * 2)

    def test_a_request_under_slow_s_is_no_line_and_one_of_slow_s_is(self):
        self.assertEqual(self.slow_lines(httpd.SLOW_S / 2), [])
        self.assertEqual(self.slow_lines(httpd.SLOW_S), ['slow GET %s %.2fs' % (HEALTH, httpd.SLOW_S)])

    def test_a_counted_wait_is_no_slow_line(self):
        wait = BASE + '/wait'
        self.assertEqual(self.slow_lines(httpd.SLOW_S + 1, Broken(), paths=(wait, HEALTH)),
                         ['slow GET %s %.2fs' % (HEALTH, httpd.SLOW_S + 1)])
        self.assertEqual(len(self.errors()), 2)         # both were answered (Broken: 500)

    def test_with_no_log_nothing_is_written(self):
        lis = self.listener(log=None)
        self.assertEqual(get(lis.port, HEALTH, self.owner).status, 200)
        self.assertEqual(self.lines, [])


# ------------------------------------------------------------------ static files
class StaticCase(httpfix.ListenerCase):
    def setUp(self):
        httpfix.ListenerCase.setUp(self)
        self.static = os.path.join(self.root, 'site', 'web')
        os.makedirs(os.path.join(self.static, 'sub'))
        self.put('app.js', 'js')
        self.put('sub/x.css', 'css')
        self.put('.hidden.js', 'hidden')
        self.put('secret.token', 'token')
        self.put('notes.md', 'md')
        self.put('../outside.js', 'outside')
        self.put('../../top.js', 'top')

    def put(self, rel, text):
        with open(os.path.join(self.static, *rel.split('/')), 'w', newline='') as f:
            f.write(text)

    def test_static_file_names_only_plain_files_of_the_folder(self):
        full = os.path.realpath(os.path.join(self.static, 'app.js'))
        self.assertEqual(httpd.static_file(self.static, '/app.js'),
                         (full, 'text/javascript; charset=utf-8'))
        self.assertEqual(httpd.static_file(self.static, '/sub/x.css')[1],
                         'text/css; charset=utf-8')
        self.assertIsNone(httpd.static_file(self.static, '/'))          # no index yet
        self.put('index.html', '<p>page</p>')
        self.assertEqual(httpd.static_file(self.static, '/')[1], 'text/html; charset=utf-8')
        drive = os.path.splitdrive(self.static)[0]
        for path in ('/../outside.js', '/sub/../../outside.js', '/..%2foutside.js',
                     '/%2e%2e/outside.js', '/%2E%2E%5Coutside.js', '/..\\outside.js',
                     '/sub\\x.css', '/sub/..\\..\\outside.js', '/../../top.js', '/..', '/.',
                     '/./app.js', '//app.js', '/sub//x.css', '/sub/', '/sub', '/app.js/',
                     '/C:/app.js', '/C:app.js', '/' + drive + '/app.js',
                     '/' + self.static.replace('\\', '/') + '/app.js',
                     self.static + '\\app.js', '\\app.js', 'app.js', '', None, 7,
                     '/app.js::$DATA', '/app.js:stream.js', '/app.js.', '/app.js ', '/app%2ejs',
                     '/app.js%00.html', '/app.js\x00.html', '/APP.JS~1', '/.hidden.js',
                     '/secret.token', '/notes.md', '/missing.js', '/app', '/nul.js', '/NUL.html',
                     '/con.js', '/com1.css', '/lpt9.txt', '/aux', '/sub/nul.js', '/a..b.js',
                     '/app.js?x=1', '/app.js#x', '/sub/x.css;v=1', '/~/app.js', '/$Recycle.js',
                     '/\u00e4pp.js', '/app.js\n'):
            with self.subTest(path=path):
                self.assertIsNone(httpd.static_file(self.static, path))
        for folder in (None, '', os.path.join(self.root, 'absent')):
            with self.subTest(folder=folder):
                self.assertIsNone(httpd.static_file(folder, '/app.js'))

    def test_a_name_with_a_plus_is_served_and_one_past_128_characters_is_not(self):
        # the one plain-name rule (kitlib.fs.names) the demo artifact store holds too
        self.put('c++.js', 'plus')
        self.assertEqual(httpd.static_file(self.static, '/c++.js'),
                         (os.path.realpath(os.path.join(self.static, 'c++.js')),
                          'text/javascript; charset=utf-8'))
        self.put('a' * 125 + '.js', 'long')                             # 128 characters
        self.assertIsNotNone(httpd.static_file(self.static, '/' + 'a' * 125 + '.js'))
        try:
            self.put('a' * 126 + '.js', 'longer')                       # 129 characters
        except OSError as e:
            self.skipTest('no 129-character name could be made here: %s' % type(e).__name__)
        self.assertIsNone(httpd.static_file(self.static, '/' + 'a' * 126 + '.js'))

    def test_the_page_is_served_without_a_credential_and_the_rest_is_not(self):
        lis = self.listener(static_dir=self.static)
        r = get(lis.port, '/')
        self.assertEqual((r.status, r.code()), (404, 'not_found'))      # no index yet
        self.assertEqual(self.errors(), [])
        self.put('index.html', '<p>page</p>')
        r = get(lis.port, '/')
        self.assertEqual((r.status, r.body), (200, b'<p>page</p>'))
        self.assertEqual(r.header('Content-Type'), ['text/html; charset=utf-8'])
        self.assertEqual(r.header('X-Content-Type-Options'), ['nosniff'])
        r = get(lis.port, '/sub/x.css?v=3', self.agent)
        self.assertEqual((r.status, r.body), (200, b'css'))
        head = send(lis.port, 'HEAD', '/app.js')
        self.assertEqual((head.status, head.body, head.header('Content-Length')),
                         (200, b'', ['2']))
        for path in ('/../outside.js', '/sub/../../outside.js', '/..%2foutside.js',
                     '/%2e%2e/outside.js', '/..\\outside.js', '/../../store/_meta.json',
                     '/../../tokens/owner.token', '/secret.token', '/.hidden.js', '/sub',
                     '/app.js::$DATA', '/nul.js', '/index.html/', '/missing.js'):
            with self.subTest(path=path):
                r = get(lis.port, path, self.owner)
                self.assertEqual((r.status, r.code()), (404, 'not_found'))
        r = post(lis.port, '/app.js', None, self.owner)
        self.assertEqual(r.status, 404, 'a write was answered with a file')
        self.assertEqual(self.errors(), [])

    def test_no_static_folder_is_a_plain_404(self):
        lis = self.listener()
        for path in ('/', '/index.html', '/app.js'):
            r = get(lis.port, path, self.owner)
            self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertEqual(self.errors(), [])

    def test_a_file_over_the_size_cap_is_not_served(self):
        self.put('big.txt', 'x' * 100)
        lis = self.listener(static_dir=self.static)
        self.assertEqual(get(lis.port, '/big.txt').status, 200)
        old, httpd.MAX_STATIC = httpd.MAX_STATIC, 99
        self.addCleanup(setattr, httpd, 'MAX_STATIC', old)
        self.assertEqual(get(lis.port, '/big.txt').status, 404)


# ------------------------------------------------------------------ the fallback slot
class FallbackCase(httpfix.ListenerCase):
    """Listener.fallback answers a GET or HEAD that no route names and that is not under /api/;
    its default is the static-file answer (StaticCase)."""

    def test_a_fallback_answers_an_unrouted_get_and_head_and_nothing_else(self):
        rec = Recorder()
        seen = []

        def fallback(request):
            seen.append((request.method, request.path))
            return httpd.Response(200, b'fell', 'text/plain; charset=utf-8')
        lis = self.listener(rec, gate=lambda r: auth.OWNER, start=False,
                            routes={('GET', '/routed'): lambda r: httpd.json_response(
                                200, {'routed': True})})
        lis.fallback = fallback
        self.assertTrue(lis.start())
        r = get(lis.port, '/s/a/b/index.html')
        self.assertEqual((r.status, r.body), (200, b'fell'))
        self.assertEqual(r.header('X-Content-Type-Options'), ['nosniff'])
        self.assertEqual(send(lis.port, 'HEAD', '/x.wasm').status, 200)
        self.assertEqual(get(lis.port, '/routed').json(), {'routed': True})
        self.assertEqual(get(lis.port, HEALTH).status, 200)
        self.assertEqual(len(rec.calls), 1)
        r = send(lis.port, 'POST', '/s/a/b/index.html', httpfix.write_headers(lis.port), b'{}')
        self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertEqual(seen, [('GET', '/s/a/b/index.html'), ('HEAD', '/x.wasm')])

    def test_the_default_is_the_static_answer(self):
        lis = self.listener(start=False)
        self.assertEqual(lis.fallback.func, httpd._static_answer)
        self.assertEqual(lis.fallback.args, (None,))


# ------------------------------------------------------------------ cross-origin /api/ reads
class ApiReadOriginCase(httpfix.ListenerCase):
    """A read under /api/ that says it came from another site, or names another origin, is
    refused before the Api is asked (step 4): a page on a sibling host (the view host) reaches
    the owner's tunnel host with the owner's cookies, so its navigations and fetches stop here."""

    def setUp(self):
        httpfix.ListenerCase.setUp(self)
        self.rec = Recorder()
        self.refused = []
        self.lis = self.listener(self.rec, gate=lambda r: auth.OWNER, origin_scheme='https',
                                 origin_refused=lambda o, h: self.refused.append((o, h)))
        self.host = '127.0.0.1:%d' % self.lis.port

    def read(self, headers, method='GET'):
        return send(self.lis.port, method, HEALTH, headers)

    def test_a_read_from_another_site_is_refused_and_the_api_never_asked(self):
        for headers in ([('Origin', 'https://view.example'), ('Sec-Fetch-Site', 'same-site')],
                        [('Sec-Fetch-Site', 'same-site')], [('Sec-Fetch-Site', 'cross-site')],
                        [('Sec-Fetch-Site', 'same-origin'), ('Sec-Fetch-Site', 'cross-site')],
                        [('Origin', 'https://view.example')], [('Origin', 'null')],
                        [('Origin', 'http://' + self.host)],
                        [('Origin', 'https://' + self.host), ('Origin', 'https://view.example')]):
            for method in ('GET', 'HEAD'):
                with self.subTest(headers=headers, method=method):
                    r = self.read(headers, method)
                    self.assertEqual(r.status, 403)
                    if method == 'GET':
                        self.assertEqual(r.json()['error']['field'], 'origin')
        self.assertEqual(self.rec.calls, [])
        self.assertEqual(self.refused, [], 'a refused read called origin_refused')

    def test_a_same_origin_read_and_one_that_says_nothing_pass(self):
        for headers in ([], [('Sec-Fetch-Site', 'same-origin')], [('Sec-Fetch-Site', 'none')],
                        [('Sec-Fetch-Site', 'same-origin'), ('Origin', 'https://' + self.host)],
                        [('Origin', 'https://' + self.host.upper())]):
            with self.subTest(headers=headers):
                self.assertEqual(self.read(headers).status, 200)
        self.assertEqual(len(self.rec.calls), 5)

    def test_a_path_outside_api_is_not_this_rule(self):
        r = send(self.lis.port, 'GET', '/index.html', [('Sec-Fetch-Site', 'cross-site')])
        self.assertEqual((r.status, r.code()), (404, 'not_found'))

    def test_a_refused_write_still_calls_origin_refused(self):
        head = [('Content-Type', 'application/json'), ('Origin', 'https://view.example')]
        r = send(self.lis.port, 'POST', TODOS, head, b'{}')
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'origin'))
        self.assertEqual(self.refused, [('view.example', self.host)])
        raw = self.listener(self.rec, gate=lambda r: auth.OWNER, origin_scheme='https',
                            origin_refused=lambda o, h: self.refused.append((o, h)),
                            routes={('POST', '/upload'): httpd.RawRoute(
                                lambda r: httpd.json_response(200, {}), OCTETS, 100)})
        r = send(raw.port, 'POST', '/upload', [('Content-Type', OCTETS),
                                               ('Origin', 'https://view.example')], b'x')
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'origin'))
        self.assertEqual(self.refused[-1], ('view.example', '127.0.0.1:%d' % raw.port))
        self.assertEqual(self.rec.calls, [])


# ------------------------------------------------------------------ the strong owner
class StrongRecorder(Recorder):
    """A Recorder that also takes the keywords a strong request adds."""

    def __init__(self):
        Recorder.__init__(self)
        self.kw = []                # the keywords of each call beyond raise_unexpected

    def call(self, method, path, role, body=None, query=None, via='', raise_unexpected=False,
             **kw):
        self.kw.append(kw)
        return Recorder.call(self, method, path, role, body, query, via, raise_unexpected)


class StrongCase(httpfix.ListenerCase):
    """Request.strong: only a gate makes a request strong, and only
    for the owner. The local gate never does: neither the owner's token nor a browser paired
    from it is the Access login."""

    def strong_gate(self, role, strong=True, seen=None):
        def gate(request):
            if seen is not None:
                seen.append(request.strong)
            request.strong = strong
            return role
        return gate

    def test_a_request_starts_not_strong(self):
        seen = []
        lis = self.listener(StrongRecorder(), gate=self.strong_gate(OWNER, seen=seen))
        get(lis.port, HEALTH)
        self.assertEqual(seen, [False])
        self.assertIs(httpd.Request('GET', '/', None).strong, False)

    def test_the_strong_owner_reaches_the_api_as_strong(self):
        rec = StrongRecorder()
        lis = self.listener(rec, gate=self.strong_gate(OWNER))
        get(lis.port, HEALTH)
        post(lis.port, TODOS, {'title': 't'})
        self.assertEqual(rec.kw, [{'strong': True}, {'strong': True}])
        self.assertEqual([c['role'] for c in rec.calls], [OWNER, OWNER])

    def test_a_strong_mark_is_dropped_for_any_caller_but_the_owner(self):
        for role in (AGENT, None, ANY, 'admin', True):
            with self.subTest(role=repr(role)):
                rec = StrongRecorder()
                lis = self.listener(rec, gate=self.strong_gate(role))
                get(lis.port, HEALTH)
                self.assertEqual(rec.kw, [{}], 'the api was told a caller who is no owner is '
                                 'strong')
                lis.close_door()

    def test_only_true_is_strong(self):
        for strong in (1, 'yes', 'true', [True], object()):
            with self.subTest(strong=repr(strong)):
                rec = StrongRecorder()
                lis = self.listener(rec, gate=self.strong_gate(OWNER, strong))
                get(lis.port, HEALTH)
                self.assertEqual(rec.kw, [{}])
                lis.close_door()

    def test_the_local_gate_never_makes_a_request_strong(self):
        rec = StrongRecorder()
        lis = self.listener(rec)
        path = post(lis.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        name, _, value = get(lis.port, path).header('Set-Cookie')[0].split(';')[0].partition('=')
        cookie = ('Cookie', '%s=%s' % (name, value))
        get(lis.port, HEALTH, self.owner)
        get(lis.port, HEALTH, self.agent)
        get(lis.port, HEALTH, headers=[cookie])
        get(lis.port, HEALTH, self.owner, headers=[cookie])
        post(lis.port, TODOS, {'title': 't'}, self.owner)
        post(lis.port, TODOS, {'title': 't'}, headers=[cookie])
        self.assertEqual([c['role'] for c in rec.calls], [OWNER, AGENT, OWNER, OWNER, OWNER,
                                                          OWNER])
        self.assertEqual(rec.kw, [{}] * 6)

    def test_an_approver_route_is_open_to_the_strong_owner_alone(self):
        def handler(a, req):
            return {'ok': True, 'decided': True}
        routes = api.ROUTES + (api.Route('POST', BASE + '/decide-test', api.APPROVER, handler),)
        with mock.patch.object(api, 'ROUTES', routes):
            strong = self.listener(gate=self.strong_gate(OWNER))
            r = post(strong.port, BASE + '/decide-test', {})
            self.assertEqual((r.status, r.json().get('decided')), (200, True))
            for role in (AGENT, None):
                weak = self.listener(gate=self.strong_gate(role))
                r = post(weak.port, BASE + '/decide-test', {})
                self.assertEqual((r.status, r.code()), (403, 'forbidden'))
            local = self.listener()
            path = post(local.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
            cookie = get(local.port, path).header('Set-Cookie')[0].split(';')[0]
            for token, headers in ((self.owner, []), (self.agent, []), (None, [('Cookie', cookie)]),
                                   (self.owner, [('Cookie', cookie)])):
                with self.subTest(token=token and token[:4], cookie=bool(headers)):
                    r = post(local.port, BASE + '/decide-test', {}, token, headers=headers)
                    self.assertEqual((r.status, r.code()), (403, 'forbidden'))
                    self.assertIn('Access', r.json()['error']['message'])


class NoApiCase(httpfix.ListenerCase):
    """A listener made with no Api (kitlib.hubsite.demo's) has no hub power: no gate's answer
    gives a request there a role or the strong mark, and no /api/ path reaches a call."""

    def no_api(self, gate, routes=None):
        lis = httpd.Listener((httpd.LOOPBACK, 0), None, gate, routes=routes, log=self.log)
        self.addCleanup(self.close, lis)
        self.assertTrue(lis.start())
        return lis

    @staticmethod
    def owner_gate(request):
        request.strong = True
        return OWNER

    def test_no_gate_answer_gives_a_role_or_the_strong_mark(self):
        seen = []

        def route(request):
            seen.append((request.role, request.strong))
            return httpd.json_response(200, {'ok': True})

        def agent_gate(request):
            return AGENT
        for gate in (self.owner_gate, agent_gate):
            lis = self.no_api(gate, {('GET', '/x'): route})
            self.assertEqual(get(lis.port, '/x', self.owner).status, 200)
            lis.close_door()
        self.assertEqual(seen, [(None, False), (None, False)])
        self.assertEqual([t for level, t in self.lines if level == 'access'],
                         ['127.0.0.1 GET /x 200 -'] * 2)

    def test_exactly_the_reviewer_answer_gives_the_reviewer_role_and_never_strong(self):
        seen = []
        marker = object()

        def route(request):
            seen.append((request.role, request.strong, request.reviewer))
            return httpd.json_response(200, {'ok': True})

        class Str(str):
            pass

        def gate_of(answer):
            def gate(request):
                request.strong = True
                request.reviewer = marker
                return answer
            return gate
        cases = ((httpd.REVIEWER, (httpd.REVIEWER, False, marker)),
                 (None, (None, False, None)), ('', (None, False, None)),
                 ('Reviewer', (None, False, None)), (Str(httpd.REVIEWER), (None, False, None)),
                 ([httpd.REVIEWER], (None, False, None)), (OWNER, (None, False, None)))
        for answer, want in cases:
            with self.subTest(answer=repr(answer)):
                del seen[:]
                lis = self.no_api(gate_of(answer), {('GET', '/x'): route})
                self.assertEqual(get(lis.port, '/x').status, 200)
                lis.close_door()
                self.assertEqual(seen, [want])
        self.assertEqual(httpd.REVIEWER, 'reviewer')
        self.assertNotIn(httpd.REVIEWER, auth.ROLES)

    def test_the_reviewer_answer_is_no_role_on_a_listener_with_an_api(self):
        rec = Recorder()

        def gate(request):
            request.reviewer = object()
            return httpd.REVIEWER
        lis = httpd.Listener((httpd.LOOPBACK, 0), rec, gate, log=self.log)
        self.addCleanup(self.close, lis)
        self.assertTrue(lis.start())
        send(lis.port, 'GET', HEALTH)
        self.assertEqual([c['role'] for c in rec.calls], [None])

    def test_the_owners_own_routes_refuse_there_even_when_wired(self):
        creds = auth.Credentials(self.tokens, port=0)
        routes = dict(httpd.pair_routes(creds))
        routes.update(httpd.stop_route(creds, lambda: self.fail('stopped'), {}))
        lis = self.no_api(self.owner_gate, routes)
        for path in (httpd.PAIR_ROUTE, httpd.STOP_ROUTE):
            with self.subTest(path=path):
                r = post(lis.port, path, None, self.owner)
                self.assertEqual((r.status, r.code()), (403, 'forbidden'))

    def test_an_api_path_is_a_404_and_no_call(self):
        lis = self.no_api(self.owner_gate)
        for r in (get(lis.port, HEALTH, self.owner), post(lis.port, TODOS, {'title': 't'},
                                                          self.owner)):
            self.assertEqual((r.status, r.code()), (404, 'not_found'))


class StrongPairCase(httpfix.ListenerCase):
    """Strong pairing: the owner logged in through Access asks the tunnel
    listener for a code, and the PC's browser that redeems it on the local listener is the
    strong owner there."""

    def setUp(self):
        httpfix.ListenerCase.setUp(self)
        auth.ensure_approval_key(self.tokens)

    def tunnel_like(self, local, role=OWNER, strong=True):
        """A listener whose gate marks the request as the tunnel's does, with the strong pairing
        route over the local listener's Credentials."""
        def gate(request):
            request.strong = strong
            return role
        return self.listener(gate=gate, routes=httpd.strong_pair_route(local.creds))

    def cookie_of(self, lis, path):
        r = get(lis.port, path)
        self.assertEqual(r.status, 303, r.body)
        return ('Cookie', r.header('Set-Cookie')[0].split(';')[0])

    def test_the_strong_owner_gets_a_code_that_pairs_a_strong_browser(self):
        rec = StrongRecorder()
        local = self.listener(rec)
        r = post(self.tunnel_like(local).port, httpd.STRONG_PAIR_ROUTE)
        self.assertEqual(r.status, 200, r.body)
        said = r.json()
        self.assertEqual(sorted(said), ['ok', 'path', 'ttl', 'url'])
        self.assertEqual((said['ok'], said['ttl']), (True, auth.PAIR_TTL_S))
        self.assertTrue(said['path'].startswith(httpd.PAIR_PATH + '?code='))
        self.assertEqual(said['url'], 'http://127.0.0.1:%d%s' % (local.port, said['path']))
        cookie = self.cookie_of(local, said['path'])
        get(local.port, HEALTH, headers=[cookie])
        post(local.port, TODOS, {'title': 't'}, headers=[cookie])
        get(local.port, HEALTH, self.owner, headers=[cookie])    # a Bearer token decides alone
        self.assertEqual(rec.kw, [{'strong': True}, {'strong': True}, {}])
        self.assertEqual([c['role'] for c in rec.calls], [OWNER] * 3)
        self.assertEqual(get(local.port, said['path']).status, 403)     # used once

    def test_a_browser_paired_by_the_owner_token_stays_weak(self):
        rec = StrongRecorder()
        local = self.listener(rec)
        path = post(local.port, httpd.PAIR_ROUTE, None, self.owner).json()['path']
        get(local.port, HEALTH, headers=[self.cookie_of(local, path)])
        self.assertEqual(rec.kw, [{}])

    def test_anyone_but_the_strong_owner_is_refused_and_no_code_is_made(self):
        local = self.listener()
        for role, strong in ((OWNER, False), (AGENT, True), (None, True)):
            with self.subTest(role=role, strong=strong):
                r = post(self.tunnel_like(local, role, strong).port, httpd.STRONG_PAIR_ROUTE)
                self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                                 (403, 'forbidden', 'role'))
                self.assertEqual(len(local.creds._codes), 0)
        # the local listener never has the route: the owner's token and its browser get no code
        r = post(local.port, httpd.STRONG_PAIR_ROUTE, None, self.owner)
        self.assertNotEqual(r.status, 200)
        self.assertEqual(len(local.creds._codes), 0)

    def test_an_approver_route_answers_a_strong_browser_on_the_local_listener(self):
        def handler(a, req):
            return {'ok': True, 'decided': True}
        routes = api.ROUTES + (api.Route('POST', BASE + '/decide-test', api.APPROVER, handler),)
        with mock.patch.object(api, 'ROUTES', routes):
            local = self.listener()
            path = post(self.tunnel_like(local).port, httpd.STRONG_PAIR_ROUTE).json()['path']
            cookie = self.cookie_of(local, path)
            r = post(local.port, BASE + '/decide-test', {}, headers=[cookie])
            self.assertEqual((r.status, r.json().get('decided')), (200, True))
            r = post(local.port, BASE + '/decide-test', {}, self.owner, headers=[cookie])
            self.assertEqual((r.status, r.code()), (403, 'forbidden'))

    def test_a_strong_code_with_no_approval_key_pairs_nothing(self):
        local = self.listener()
        path = post(self.tunnel_like(local).port, httpd.STRONG_PAIR_ROUTE).json()['path']
        os.remove(os.path.join(self.tokens, auth.APPROVAL_FILE))
        self.assertEqual(get(local.port, path).status, 403)


# ------------------------------------------------------------------ uploads (RawRoute)
UPLOAD = BASE + '/upload-test'
OCTETS = 'application/octet-stream'


class UploadCase(httpfix.ListenerCase):
    """A RawRoute: its POST's headers are checked with the route's own type and cap, then the
    handler reads the body itself through request.stream."""

    def raw_listener(self, handler=None, max_body=1 << 16, **kw):
        self.seen = []                  # (role, bytes read, .left, .short, reads counted)

        def read_all(request):
            lis = self.lis
            data = request.stream.read()
            self.seen.append((request.role, data, request.stream.left, request.stream.short,
                              lis.await_reads(1, 0), request.body))
            return httpd.json_response(200, {'ok': True, 'n': len(data)})
        self.lis = self.listener(routes={('POST', UPLOAD): httpd.RawRoute(
            handler or read_all, OCTETS, max_body)}, **kw)
        return self.lis

    def upload(self, lis, body, ctype=OCTETS, token=None, extra=()):
        head = [('Content-Type', ctype), ('Origin', 'http://127.0.0.1:%d' % lis.port)]
        if token is not False:
            head.append(httpfix.bearer(token or self.agent))
        return send(lis.port, 'POST', UPLOAD, head + list(extra), body)

    def test_the_handler_reads_exactly_the_body_and_it_is_counted_as_a_read(self):
        lis = self.raw_listener()
        body = bytes(range(256)) * 40
        r = self.upload(lis, body)
        self.assertEqual((r.status, r.json()['n']), (200, len(body)), r.body)
        self.assertEqual(self.seen, [(AGENT, body, 0, False, True, None)])
        self.assertFalse(lis.await_reads(1, 0))
        self.assertEqual(self.upload(lis, b'').json()['n'], 0)

    def test_the_route_has_its_own_content_type_and_json_is_refused_there(self):
        lis = self.raw_listener()
        for ctype in ('application/json', 'text/plain', 'application/octet-streamx', ''):
            with self.subTest(ctype=ctype):
                r = self.upload(lis, b'{}', ctype)
                self.assertEqual((r.status, r.json()['error']['field']), (415, 'content-type'))
        self.assertEqual(self.upload(lis, b'x', 'Application/Octet-Stream; q=1').status, 200)
        # and every other write still takes JSON alone
        r = send(lis.port, 'POST', TODOS, [httpfix.bearer(self.owner), ('Content-Type', OCTETS),
                                           ('Origin', 'http://127.0.0.1:%d' % lis.port)], b'{}')
        self.assertEqual(r.status, 415)
        self.assertEqual(len(self.seen), 1)

    def test_the_route_has_its_own_cap_above_or_below_the_listeners(self):
        lis = self.raw_listener(max_body=100)
        self.assertEqual(self.upload(lis, b'x' * 100).status, 200)
        r = self.upload(lis, b'x' * 101)
        self.assertEqual((r.status, r.json()['error']['field']), (413, 'body'))
        big = self.raw_listener(max_body=1 << 16)
        big.max_body = 64               # the listener's own cap is for JSON writes only
        self.assertEqual(self.upload(big, b'x' * 1000).status, 200)
        self.assertEqual(len(self.seen), 1)

    def test_the_other_write_rules_hold_before_the_handler(self):
        lis = self.raw_listener()
        r = send(lis.port, 'POST', UPLOAD, [('Content-Type', OCTETS), httpfix.bearer(self.agent),
                                            ('Origin', 'http://evil.example')], b'x')
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'origin'))
        r = self.upload(lis, b'x', extra=[('Transfer-Encoding', 'chunked')])
        self.assertEqual(r.status, 411)
        r = self.upload(lis, b'x', extra=[('Content-Length', 'x1')])
        self.assertEqual(r.status, 400)
        self.assertEqual(self.seen, [])

    def test_a_body_shorter_than_its_length_reads_short(self):
        lis = self.raw_listener()
        head = ('POST %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n'
                'Content-Type: %s\r\nOrigin: http://127.0.0.1:%d\r\nContent-Length: 40\r\n'
                '\r\n' % (UPLOAD, lis.port, self.agent, OCTETS, lis.port))
        answer = httpfix.raw(lis.port, head.encode('ascii') + b'0123456789')
        self.assertTrue(answer.startswith(b'HTTP/1.1 200 '), answer[:40])
        self.assertEqual(self.seen, [(AGENT, b'0123456789', 30, True, True, None)])

    def test_readline_and_discard(self):
        got = []

        def handler(request):
            s = request.stream
            got.append((s.readline(8), s.readline(100), s.left))
            s.discard()
            got.append((s.left, s.read(10)))
            return httpd.json_response(200, {'ok': True})
        lis = self.raw_listener(handler, 1 << 20)
        body = b'{"a":1}\n' + b'p' * 300000
        self.assertEqual(self.upload(lis, body).status, 200)
        self.assertEqual(got, [(b'{"a":1}\n', b'p' * 100, 300000 - 100), (0, b'')])

    def test_a_handler_that_reads_nothing_is_still_answered(self):
        lis = self.raw_listener(lambda request: httpd.refusal(403, 'forbidden', 'no', 'role'),
                                1 << 20)
        for _ in range(3):
            r = self.upload(lis, b'x' * 200000, token=False)
            self.assertEqual((r.status, r.json()['error']['field']), (403, 'role'))
        self.assertEqual(self.errors(), [])

    def test_an_upload_cut_by_the_closing_door_is_503_store(self):
        cut = []

        def handler(request):
            try:
                while request.stream.read(1024):
                    pass
            except httpd.StreamClosed:
                cut.append(True)
                raise
            return httpd.json_response(200, {'ok': True})
        lis = self.raw_listener(handler)
        s = self.connect(lis)
        s.sendall(('POST %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n'
                   'Content-Type: %s\r\nOrigin: http://127.0.0.1:%d\r\nContent-Length: 4000\r\n'
                   '\r\n' % (UPLOAD, lis.port, self.agent, OCTETS, lis.port)).encode('ascii')
                  + b'x' * 100)
        self.assertTrue(lis.await_reads(1, TIMEOUT))
        self.assertFalse(lis.drain(0))
        lis.close_door()
        self.assertTrue(lis.drain(TIMEOUT), 'an upload that never came kept the drain waiting')
        answer = httpfix.read_all(s)
        self.assertTrue(answer.startswith(b'HTTP/1.1 503 '), answer[:40])
        self.assertIn(httpd.CLOSING.encode('ascii'), answer)
        self.assertIn(b'"code":"store"', answer)
        self.assertEqual(cut, [True])
        self.assertTrue(issubclass(httpd.StreamClosed, Exception))
        self.assertFalse(issubclass(httpd.StreamClosed, OSError))
        self.assertEqual(self.errors(), [])

    def test_a_closed_door_refuses_an_upload_before_its_handler(self):
        lis = self.raw_listener()
        s = self.connect(lis)
        lis.close_door()
        try:
            s.sendall(('POST %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Length: 1\r\n\r\nx'
                       % (UPLOAD, lis.port)).encode('ascii'))
            answer = httpfix.read_all(s)
        except OSError:                 # no longer accepted: the connection was reset
            answer = b''
        self.assertTrue(answer.startswith(b'HTTP/1.1 503 ') or answer == b'', answer[:40])
        self.assertEqual(self.seen, [])

    def test_an_upload_is_no_slow_line(self):
        with mock.patch.object(httpd, '_clock', StepClock(httpd.SLOW_S + 1)):
            lis = self.raw_listener()
            self.upload(lis, b'x' * 10)
            get(lis.port, HEALTH, self.agent)
            lis.stop(TIMEOUT)
        self.assertEqual([t for level, t in self.lines if level == 'slow'],
                         ['slow GET %s %.2fs' % (HEALTH, httpd.SLOW_S + 1)])

    def test_a_raw_route_under_another_method_is_a_plain_route(self):
        lis = self.listener(routes={('GET', UPLOAD): httpd.RawRoute(
            lambda request: httpd.json_response(200, {'stream': request.stream is None}),
            OCTETS, 10)})
        self.assertEqual(get(lis.port, UPLOAD, self.agent).json(), {'stream': True})


if __name__ == '__main__':
    unittest.main()
