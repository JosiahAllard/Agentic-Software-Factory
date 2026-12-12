"""kitlib.hubsite.demoadmin: the demo store's admin routes on a loopback listener, over a real
socket and a real artifact store in a temp folder."""
import hashlib
import json
import os
import socket
import unittest
from unittest import mock

from kitlib.demosite import artifacts, feedback
from kitlib.fs import writelock
from kitlib.hubclient import client, errors, localask
from kitlib.hubsite import demoadmin, httpd
from kitlib.hubsite.api import AGENT, OWNER
from kitlib.hubvalidate import pagecheck
from tests.hubsite import httpfix
from tests.hubsite.httpfix import TIMEOUT, send

PATH = demoadmin.VERSIONS_PATH
OCTETS = demoadmin.UPLOAD_TYPE
REPO = 'example.invalid/owner/game'
NOW = 1765400000.0

CHURN = httpfix.ChurnGuard(__name__, 64)


def setUpModule():
    CHURN.start()


def tearDownModule():
    CHURN.check()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def meta(data, **kw):
    out = {'project': 'puzzlebox', 'version': '1.0', 'kind': 'download',
           'filename': 'puzzlebox.zip', 'sha256': sha(data), 'changes': ['First playable'],
           'repo': REPO}
    out.update(kw)
    return out


def body_of(data, **kw):
    return json.dumps(meta(data, **kw)).encode('utf-8') + b'\n' + data


class FakeStream(object):
    """httpd's request.stream over bytes, recording whether discard() was called."""

    def __init__(self, data):
        self._data = data
        self.left = len(data)
        self.short = False
        self.discarded = False

    def _take(self, n, line):
        start = len(self._data) - self.left
        n = self.left if n is None or n < 0 else min(n, self.left)
        got = self._data[start:start + n]
        if line and b'\n' in got:
            got = got[:got.index(b'\n') + 1]
        self.left -= len(got)
        return got

    def read(self, n=-1):
        return self._take(n, False)

    def readline(self, limit=-1):
        return self._take(limit, True)

    def discard(self):
        self.discarded = True
        self.left = 0


class FakeRequest(object):
    def __init__(self, role, stream):
        self.role = role
        self.stream = stream


class AdminCase(httpfix.ListenerCase):
    def setUp(self):
        httpfix.ListenerCase.setUp(self)
        self.art = artifacts.Store(os.path.join(self.root, 'artifacts'),
                                   artifacts.Limits(8 << 20, 64 << 20, None, 3))
        self.lis = self.listener()
        self.lis.routes.update(demoadmin.routes(self.art))

    def head(self, lis=None, token=None, ctype=OCTETS):
        lis = lis or self.lis
        out = [('Content-Type', ctype), ('Origin', 'http://127.0.0.1:%d' % lis.port)]
        if token is not False:
            out.append(httpfix.bearer(token or self.agent))
        return out

    def upload(self, body, token=None, ctype=OCTETS, lis=None):
        lis = lis or self.lis
        return send(lis.port, 'POST', PATH, self.head(lis, token, ctype), body)

    def versions(self):
        return [m['version'] for _, _, ms in self.art.projects() for m in ms]

    def staging_left(self):
        return os.listdir(os.path.join(self.art.root, artifacts.STAGING)) \
            if os.path.isdir(os.path.join(self.art.root, artifacts.STAGING)) else []


class ListTest(AdminCase):
    def test_get_and_head_list_the_versions_for_the_owner_and_an_agent(self):
        data = b'game'
        with mock.patch('time.time', return_value=NOW):
            self.assertEqual(self.upload(body_of(data)).status, 200)
        for token in (self.agent, self.owner):
            r = send(self.lis.port, 'GET', PATH, [httpfix.bearer(token)])
            self.assertEqual(r.status, 200)
            self.assertEqual(r.json(), {'ok': True, 'projects': [{
                'project': 'puzzlebox', 'repo': REPO,
                'versions': self.art.projects()[0][2]}]})
            r = send(self.lis.port, 'HEAD', PATH, [httpfix.bearer(token)])
            self.assertEqual((r.status, r.body), (200, b''))

    def test_no_role_is_403_role_for_get_head_and_post(self):
        for method in ('GET', 'HEAD'):
            r = send(self.lis.port, method, PATH)
            self.assertEqual(r.status, 403)
            if method == 'GET':
                self.assertEqual((r.code(), r.json()['error']['field']), ('forbidden', 'role'))
        r = self.upload(body_of(b'x'), token=False)
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'role'))
        self.assertEqual(self.versions(), [])

    def test_with_no_store_the_path_is_the_apis_404_or_its_403_role(self):
        bare = self.listener()          # a local listener whose demo serves no store
        r = send(bare.port, 'GET', PATH, [httpfix.bearer(self.agent)])
        self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertEqual(send(bare.port, 'HEAD', PATH, [httpfix.bearer(self.agent)]).status, 404)
        r = send(bare.port, 'GET', PATH)
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'role'))
        self.assertEqual(send(bare.port, 'HEAD', PATH).status, 403)
        # an upload there is a JSON write's 415 (its body is not read)
        r = self.upload(body_of(b'x'), lis=bare)
        self.assertEqual((r.status, r.json()['error']['field']), (415, 'content-type'))

    def test_a_listener_with_the_tunnels_gate_and_none_of_the_routes_answers_404(self):
        tunnel = self.listener(gate=lambda request: OWNER, agent_words=True,
                               origin_scheme='https', host_rule=None)
        r = send(tunnel.port, 'GET', PATH)
        self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertEqual(send(tunnel.port, 'HEAD', PATH).status, 404)
        r = send(tunnel.port, 'POST', PATH, [('Content-Type', OCTETS), (
            'Origin', 'https://127.0.0.1:%d' % tunnel.port)], body_of(b'x'))
        self.assertEqual(r.status, 415)


class PublishTest(AdminCase):
    def test_an_upload_is_published_and_its_manifest_answered(self):
        data = os.urandom(300000)
        with mock.patch('time.time', return_value=NOW):
            r = self.upload(body_of(data), token=self.owner)
        self.assertEqual(r.status, 200, r.body)
        m = r.json()['manifest']
        self.assertEqual((m['size'], m['sha256'], m['repo'], m['entry']),
                         (len(data), sha(data), REPO, None))
        f, size, _ = self.art.open_payload('puzzlebox', '1.0')
        with f:
            self.assertEqual(f.read(), data)
        self.assertEqual(self.staging_left(), [])

    def test_a_json_upload_is_415_and_reaches_no_handler(self):
        r = self.upload(body_of(b'x'), ctype='application/json')
        self.assertEqual((r.status, r.json()['error']['field']), (415, 'content-type'))
        self.assertEqual(self.versions(), [])

    def test_a_body_over_max_file_and_the_meta_line_is_413(self):
        r = send(self.lis.port, 'POST', PATH, self.head() + [(
            'Content-Length', str(self.art.limits.max_file + demoadmin.META_MAX + 1))])
        self.assertEqual((r.status, r.json()['error']['field']), (413, 'body'))

    def test_a_bad_first_line_is_400_meta(self):
        good = meta(b'x')
        for first in (b'not json\n', b'[1]\n', json.dumps(good).encode('utf-8'),
                      json.dumps(dict(good, extra=1)).encode('utf-8') + b'\n',
                      json.dumps({k: v for k, v in good.items() if k != 'repo'}).encode('utf-8')
                      + b'\n', b'{"a": "' + b'x' * demoadmin.META_MAX + b'"}\n'):
            with self.subTest(first=first[:30]):
                r = self.upload(first + b'x')
                self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                                 (400, 'invalid', 'meta'))
        self.assertEqual(self.versions(), [])

    def test_a_publish_refusal_is_400_with_its_field(self):
        for kw, field in (({'sha256': sha(b'other')}, 'sha256'), ({'kind': 'zip'}, 'kind'),
                          ({'project': 'Bad Name'}, 'project'), ({'repo': 'nowhere'}, 'repo')):
            with self.subTest(field=field):
                r = self.upload(body_of(b'payload', **kw))
                self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                                 (400, 'invalid', field))
        self.assertEqual(self.versions(), [])
        self.assertEqual(self.staging_left(), [])

    def test_a_published_version_is_409(self):
        with mock.patch('time.time', return_value=NOW):
            self.assertEqual(self.upload(body_of(b'a')).status, 200)
            r = self.upload(body_of(b'b', version='1.0'.upper()))
        self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                         (409, 'conflict', 'version'))

    def test_the_day_bound_is_429_busy_with_retry_after(self):
        with mock.patch('time.time', return_value=NOW):
            for i in range(3):
                self.assertEqual(self.upload(body_of(b'v', version='1.%d' % i)).status, 200)
            r = self.upload(body_of(b'v', version='1.9'))
        self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                         (429, 'busy', 'version'))
        self.assertEqual(r.header('Retry-After'), [str(artifacts.DAY_S)])

    def test_every_store_cause_is_one_503_store_with_a_fixed_message(self):
        busy = writelock.WriteLockError('held by another')

        def held(*a, **kw):
            raise busy
        causes = (('lock', mock.patch.object(writelock, 'locked', held)),
                  ('staging', mock.patch.object(artifacts.os, 'makedirs',
                                                side_effect=OSError(28, 'no space'))),
                  ('placing', mock.patch.object(artifacts.replace, 'replace',
                                                side_effect=OSError(5, 'io error'))))
        for i, (cause, patch) in enumerate(causes):
            with self.subTest(cause=cause), patch:
                r = self.upload(body_of(b'v', version='2.%d' % i))
                self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                                 (503, 'store', 'store'))
                self.assertEqual(r.json()['error']['message'], demoadmin.STORE_SAYS)
                self.assertNotIn(self.art.root, r.body.decode('utf-8'))
        self.assertEqual(self.versions(), [])

    def test_a_refusal_after_the_role_reads_a_large_body_away_and_is_answered(self):
        # far over httpd's LINGER_BYTES, over a real socket: the answer arrives and nothing is
        # logged (that the route reads it away is shown with a FakeStream below)
        big = artifacts.Store(os.path.join(self.root, 'big'),
                              artifacts.Limits(64 << 20, 64 << 20, None))
        lis = self.listener(routes=demoadmin.routes(big))
        data = b'z' * (8 * httpd.LINGER_BYTES)
        for _ in range(2):
            # refused before the store reads a byte of the payload
            r = self.upload(body_of(data, kind='zip'), lis=lis)
            self.assertEqual((r.status, r.json()['error']['field']), (400, 'kind'))
        self.assertEqual(self.errors(), [])

    def test_every_refusal_after_the_role_reads_the_whole_body_away(self):
        # over loopback the client's bytes sit in buffers either way, so the read is shown here
        handler = demoadmin.routes(self.art)[('POST', PATH)].handler
        with mock.patch('time.time', return_value=NOW):
            for i in range(3):
                self.assertEqual(self.upload(body_of(b'v', version='1.%d' % i)).status, 200)
            self.assertEqual(self.upload(body_of(b'v', project='solo')).status, 200)
        payload = b'p' * 200000
        cases = ((b'not json\n' + payload, 400), (body_of(payload, kind='zip'), 400),
                 (body_of(payload, sha256=sha(b'other'), project='other'), 400),
                 (body_of(payload, project='solo'), 409), (body_of(payload, version='1.7'), 429))
        for body, status in cases:
            with self.subTest(status=status, body=body[:20]):
                stream = FakeStream(body)
                with mock.patch('time.time', return_value=NOW):
                    r = handler(FakeRequest(AGENT, stream))
                self.assertEqual(r.status, status)
                self.assertEqual((stream.left, stream.discarded), (0, True))
        stream = FakeStream(body_of(payload))
        self.assertEqual(handler(FakeRequest(None, stream)).status, 403)
        self.assertEqual(stream.left, len(body_of(payload)), 'a request with no role was read')

    def test_a_body_shorter_than_its_length_is_400_body(self):
        first = json.dumps(meta(b'0123456789' * 4)).encode('utf-8') + b'\n'
        head = ('POST %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n'
                'Content-Type: %s\r\nOrigin: http://127.0.0.1:%d\r\nContent-Length: %d\r\n\r\n'
                % (PATH, self.lis.port, self.agent, OCTETS, self.lis.port, len(first) + 40))
        answer = httpfix.raw(self.lis.port, head.encode('ascii') + first + b'0123456789')
        self.assertTrue(answer.startswith(b'HTTP/1.1 400 '), answer[:40])
        self.assertIn(b'"field":"body"', answer)
        self.assertEqual(self.versions(), [])
        self.assertEqual(self.staging_left(), [])

    def test_a_door_closing_mid_upload_is_503_store_and_stages_nothing(self):
        first = json.dumps(meta(b'x' * 4000)).encode('utf-8') + b'\n'
        s = self.connect(self.lis)
        s.sendall(('POST %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n'
                   'Content-Type: %s\r\nOrigin: http://127.0.0.1:%d\r\nContent-Length: %d\r\n'
                   '\r\n' % (PATH, self.lis.port, self.agent, OCTETS, self.lis.port,
                             len(first) + 4000)).encode('ascii') + first + b'x' * 100)
        self.assertTrue(self.lis.await_reads(1, TIMEOUT))
        self.lis.close_door()
        self.assertTrue(self.lis.drain(TIMEOUT))
        try:
            answer = httpfix.read_all(s)
        except (socket.timeout, OSError) as e:
            self.fail('no answer: %s' % e)
        self.assertTrue(answer.startswith(b'HTTP/1.1 503 '), answer[:40])
        self.assertIn(httpd.CLOSING.encode('ascii'), answer)
        self.assertEqual(self.versions(), [])
        self.assertEqual(self.staging_left(), [])
        self.assertEqual(self.errors(), [])

    def test_the_route_cap_is_max_file_and_the_meta_line(self):
        route = demoadmin.routes(self.art)[('POST', PATH)]
        self.assertIsInstance(route, httpd.RawRoute)
        self.assertEqual((route.content_type, route.max_body),
                         (OCTETS, (8 << 20) + demoadmin.META_MAX))
        feed = demoadmin.FEEDBACK_PATH
        self.assertEqual(sorted(demoadmin.routes(self.art)),
                         [('GET', feed), ('GET', PATH), ('HEAD', feed), ('HEAD', PATH),
                          ('POST', demoadmin.TRIAGE_PATH), ('POST', PATH)])
        self.assertEqual(demoadmin.CALLERS, (OWNER, AGENT))


class FeedbackTest(AdminCase):
    FEED = demoadmin.FEEDBACK_PATH

    def setUp(self):
        AdminCase.setUp(self)
        with mock.patch('time.time', return_value=NOW):
            self.assertEqual(self.upload(body_of(b'game')).status, 200)
            self.assertEqual(self.upload(body_of(b'game2', version='1.1')).status, 200)
        notes = feedback.Feedback(self.art, now=lambda: NOW)
        self.one = notes.post('puzzlebox', '1.0', 'reviewer-aaaaaa', '<b>floaty</b> jump')
        self.two = notes.post('puzzlebox', '1.1', 'reviewer-aaaaaa', 'better')

    def get(self, query, token=None):
        return send(self.lis.port, 'GET', self.FEED + query,
                    [httpfix.bearer(token or self.agent)] if token is not False else [])

    def shown(self, entry, mark=None):
        return dict(entry, triage=mark, html=pagecheck.esc(entry['text']))

    def test_the_entries_by_project_and_version_with_the_untrusted_note(self):
        for token in (self.agent, self.owner):
            r = self.get('?project=puzzlebox', token)
            self.assertEqual(r.status, 200)
            self.assertEqual(r.json(), {'ok': True, 'untrusted': demoadmin.UNTRUSTED,
                                        'entries': [self.shown(self.one), self.shown(self.two)]})
        self.assertEqual(self.get('?project=puzzlebox&version=1.1').json()['entries'],
                         [self.shown(self.two)])
        self.assertEqual(self.get('?project=puzzlebox').json()['entries'][0]['html'],
                         '&lt;b&gt;floaty&lt;/b&gt; jump')
        self.assertEqual(self.get('?project=nobox').json()['entries'], [])
        r = send(self.lis.port, 'HEAD', self.FEED + '?project=puzzlebox',
                 [httpfix.bearer(self.agent)])
        self.assertEqual((r.status, r.body), (200, b''))

    def test_no_role_no_project_and_an_unreadable_file_are_refused(self):
        r = self.get('?project=puzzlebox', token=False)
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'role'))
        r = self.get('')
        self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                         (400, 'invalid', 'project'))
        path = os.path.join(self.art.root, feedback.FOLDER, 'puzzlebox', '1.0' + feedback.SUFFIX)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{torn')
        r = self.get('?project=puzzlebox')
        self.assertEqual((r.status, r.code()), (503, 'store'))
        self.assertEqual(r.json()['error']['message'], demoadmin.FEEDBACK_SAYS)

    def triage(self, body, token=None):
        return httpfix.post(self.lis.port, demoadmin.TRIAGE_PATH, body,
                            token=self.agent if token is None else token)

    def test_a_mark_is_written_and_untriaged_leaves_its_entry_out(self):
        body = {'project': 'puzzlebox', 'version': '1.0', 'n': [1], 'outcome': 'ask',
                'ref': 'Q-7', 'page': 'demo-puzzlebox-1.0', 'by': 'game'}
        r = self.triage(body)
        self.assertEqual(r.status, 200)
        mark = r.json()['marks'][0]
        self.assertEqual((mark['n'], mark['outcome'], mark['ref'], mark['note']),
                         (1, 'ask', 'Q-7', ''))
        self.assertEqual(self.get('?project=puzzlebox').json()['entries'],
                         [self.shown(self.one, mark), self.shown(self.two)])
        self.assertEqual(self.get('?project=puzzlebox&untriaged=1').json()['entries'],
                         [self.shown(self.two)])
        r = self.triage(body)
        self.assertEqual((r.status, r.code(), r.json()['error']['field']), (400, 'invalid', 'n'))

    def test_a_triage_refused_by_role_body_or_store(self):
        body = {'project': 'puzzlebox', 'version': '1.0', 'n': [1], 'outcome': 'fix',
                'ref': 'GAME-1', 'page': 'p', 'by': 'game'}
        r = self.triage(body, token=False)
        self.assertEqual((r.status, r.json()['error']['field']), (403, 'role'))
        r = self.triage(dict(body, extra=1))
        self.assertEqual((r.status, r.json()['error']['field']), (400, 'body'))
        r = self.triage({k: v for k, v in body.items() if k != 'page'})
        self.assertEqual((r.status, r.json()['error']['field']), (400, 'body'))
        r = self.triage(dict(body, outcome='later'))
        self.assertEqual((r.status, r.json()['error']['field']), (400, 'outcome'))
        path = os.path.join(self.art.root, feedback.FOLDER, 'puzzlebox', '1.0' + feedback.SUFFIX)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{torn')
        r = self.triage(body)
        self.assertEqual((r.status, r.code()), (503, 'store'))


class ClientUploadTest(AdminCase):
    """kitlib.hubclient's upload: Client.upload through localask.ask's `upload`."""

    def test_the_client_uploads_chunks_and_reads_the_answer(self):
        data = os.urandom(200000)
        body = body_of(data)
        chunks = (body[i:i + 65536] for i in range(0, len(body), 65536))
        c = client.Client(self.lis.port, tokens=self.tokens, via=localask.VIA_MCP)
        with mock.patch('time.time', return_value=NOW):
            got = c.upload('/demo/versions', AGENT, OCTETS, chunks, len(body))
        self.assertEqual((got['ok'], got['manifest']['sha256']), (True, sha(data)))
        with self.assertRaises(errors.Refused) as cm:
            c.upload('/demo/versions', AGENT, OCTETS, [body], len(body))
        self.assertEqual((cm.exception.status, cm.exception.code), (409, 'conflict'))
        self.assertEqual(c.get('/demo/versions')['projects'][0]['project'], 'puzzlebox')
        self.assertEqual(localask.UPLOAD_TIMEOUT_S, 300)


if __name__ == '__main__':
    unittest.main()
