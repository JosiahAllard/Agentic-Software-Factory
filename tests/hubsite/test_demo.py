"""kitlib.hubsite.demo: the demo listener, a door with no hub power that lets in a reviewer on the
roster with a token of the demo's own Access application. Every listener test binds port 0 on the
loopback address, talks to it over a real socket, and stops what it started."""
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from kitlib.demosite import artifacts, feedback
from kitlib.hubclient import settings as hub_settings
from kitlib.hubsite import api, auth, demo, httpd, reviewers, tunnel
from tests.hubsite import access_keys as ak
from tests.hubsite import httpfix
from tests.hubsite.httpfix import TIMEOUT, bearer, send
from tests.hubsite.test_reviewers import write_roster

# the loopback ports this module's listeners leave in TIME_WAIT (httpfix.ChurnGuard); send()
# resets each connection, so the route walk's requests leave none
CHURN = httpfix.ChurnGuard(__name__, 64)
# what a request sends that no log line or answer may hold (credential hygiene)
MARKS = ('cookie-mark-7f3a', 'bearer-mark-91c2', 'access-mark-4be8')
DEMO_AUD = 'kit-test-demo-audience-tag'     # the demo's own Access application (invented)
REVIEWER_NAME = 'reviewer-qqqqqq'
REVIEWER_EMAIL = 'listed.reviewer@example.invalid'
STRANGER_EMAIL = 'unlisted.person@example.invalid'


def setUpModule():
    CHURN.start()


def tearDownModule():
    CHURN.check()


def filled(pattern):
    """A route pattern with every {name} segment filled in."""
    return re.sub(r'\{[a-z_]+\}', 'x1', pattern)


def demo_settings(team=ak.TEAM, aud=DEMO_AUD, owner_aud=ak.AUD):
    """Hub Settings with the owner's Access application and the demo's beside it, port 0."""
    return hub_settings.Settings(
        port=1, tunnel_port=2, store=None, commit_every_s=1, push=False, backlog_refresh_s=30,
        access=hub_settings.Access(team, owner_aud, (ak.EMAIL,)),
        demo=hub_settings.Demo(0, aud))


def reviewer_token(email=REVIEWER_EMAIL, aud=DEMO_AUD):
    return ak.token(ak.KEY_A, ak.claims(aud=[aud], email=email))


def keys_for(team):
    return {ak.KEY_A.kid: ak.jwk(ak.KEY_A)}


class _Request(object):
    """What the gate reads of a request: one header, and the marks it may set."""

    def __init__(self, token):
        self.token = token
        self.strong = False
        self.reviewer = None
        self.read = []

    def header(self, name):
        self.read.append(name)
        return self.token if name == tunnel.HEADER else None


class RosterMixin(object):
    PROJECTS = ['alpha', 'beta']        # the listed reviewer's projects

    def make_roster(self):
        folder = tempfile.mkdtemp(prefix='kit-hubdemo-roster-')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, reviewers.FILE_NAME)
        write_roster(path, [(REVIEWER_NAME, REVIEWER_EMAIL, self.PROJECTS)])
        return reviewers.Roster(path)


class GateTest(RosterMixin, unittest.TestCase):
    """demo.DemoGate on its own: what it answers, sets and logs."""

    def setUp(self):
        self.roster = self.make_roster()
        self.lines = []
        self.clock = [1000.0]

    def gate(self, settings=None):
        return demo.DemoGate(settings or demo_settings(), self.roster, keys_for(ak.TEAM),
                             now=lambda: ak.NOW, log=lambda l, t: self.lines.append((l, t)),
                             clock=lambda: self.clock[0])

    def refused(self, answer):
        self.assertIsInstance(answer, httpd.Response)
        self.assertEqual(answer.status, 403)
        self.assertEqual(json.loads(answer.body.decode('utf-8'))['error']['field'], 'access')

    def test_a_listed_reviewer_is_the_reviewer_role_and_never_the_owner_or_strong(self):
        request = _Request(reviewer_token())
        answer = self.gate()(request)
        self.assertEqual(answer, httpd.REVIEWER)
        self.assertNotIn(answer, auth.ROLES)
        self.assertIs(request.strong, False)
        self.assertEqual(request.reviewer,
                         reviewers.Reviewer(REVIEWER_NAME, frozenset(['alpha', 'beta'])))
        self.assertEqual(request.read, [tunnel.HEADER])     # no cookie, no Authorization
        self.assertEqual(self.lines, [])

    def test_a_token_of_the_owners_application_is_refused(self):
        # the owner's own email and the owner's audience: the demo is a second application
        gate = self.gate()
        for token in (ak.token(ak.KEY_A), reviewer_token(aud=ak.AUD)):
            request = _Request(token)
            self.refused(gate(request))
            self.assertIsNone(request.reviewer)
            self.assertIs(request.strong, False)
        self.assertEqual(self.lines, [('note', demo.REFUSAL_LINE % 'wrong-audience')])

    def test_an_email_not_on_the_roster_is_refused(self):
        request = _Request(reviewer_token(STRANGER_EMAIL))
        self.refused(self.gate()(request))
        self.assertIsNone(request.reviewer)
        self.assertEqual(self.lines, [('note', demo.REFUSAL_LINE % 'email-not-allowed')])

    def test_a_reviewer_the_roster_no_longer_finds_is_refused(self):
        # verify passed on the allow-list, then find() gives None: removed in between
        with mock.patch.object(self.roster, 'find', return_value=None):
            request = _Request(reviewer_token())
            self.refused(self.gate()(request))
        self.assertIsNone(request.reviewer)
        self.assertEqual(self.lines, [('note', demo.REFUSAL_LINE % 'email-not-allowed')])

    def test_a_removal_refuses_at_once(self):
        gate = self.gate()
        self.assertEqual(gate(_Request(reviewer_token())), httpd.REVIEWER)
        self.roster.remove(REVIEWER_NAME)
        self.refused(gate(_Request(reviewer_token())))

    def test_an_empty_roster_lets_nobody_in_and_says_so_as_a_note(self):
        self.roster.remove(REVIEWER_NAME)
        self.refused(self.gate()(_Request(reviewer_token())))
        self.assertEqual(self.lines, [('note', demo.REFUSAL_LINE % 'email-not-allowed'
                                       + ' (%s)' % demo.NO_REVIEWERS)])

    def test_no_line_holds_an_email_or_a_token(self):
        token = reviewer_token(STRANGER_EMAIL)
        for t in (token, reviewer_token(aud=ak.AUD), token + 'x'):
            self.clock[0] += tunnel.SAY_EVERY_S
            self.gate()(_Request(t))
        self.assertEqual(len(self.lines), 3)
        for _, text in self.lines:
            for secret in (token, REVIEWER_EMAIL, STRANGER_EMAIL, 'example', REVIEWER_NAME):
                self.assertNotIn(secret, text)

    def test_a_stopped_gate_admits_nobody(self):
        gate = self.gate()
        gate.stop()
        request = _Request(reviewer_token())
        self.refused(gate(request))
        self.assertIsNone(request.reviewer)


class VisibleTest(unittest.TestCase):
    """demo.visible: the one judge of which project a request may see."""

    def test_only_a_reviewer_sees_and_only_its_own_projects(self):
        mine = reviewers.Reviewer(REVIEWER_NAME, frozenset(['alpha', 'beta']))
        none = reviewers.Reviewer(REVIEWER_NAME, frozenset())
        for role, reviewer, project, seen in (
                (httpd.REVIEWER, mine, 'alpha', True),
                (httpd.REVIEWER, mine, 'beta', True),
                (httpd.REVIEWER, mine, 'gamma', False),          # another's project
                (httpd.REVIEWER, mine, 'Alpha', False),          # names compare exactly
                (httpd.REVIEWER, mine, None, False),             # no project asked
                (httpd.REVIEWER, mine, '', False),
                (httpd.REVIEWER, none, 'alpha', False),          # a reviewer with none
                (httpd.REVIEWER, None, 'alpha', False),          # no reviewer set
                (None, mine, 'alpha', False),                    # no role
                (auth.OWNER, mine, 'alpha', False),              # never a hub role
                (auth.AGENT, mine, 'alpha', False),
                ('Reviewer', mine, 'alpha', False)):
            with self.subTest(role=role, project=project, reviewer=reviewer is not None):
                request = mock.Mock(spec=['role', 'reviewer'], role=role, reviewer=reviewer)
                self.assertIs(demo.visible(request, project), seen)


class CheckTest(unittest.TestCase):
    def test_the_settings_it_cannot_serve(self):
        for settings, phrase in ((demo_settings(team=''), demo.NO_TEAM),
                                 (demo_settings(aud=''), demo.NO_AUD),
                                 (demo_settings(aud=ak.AUD), demo.SAME_AUD),
                                 (demo_settings(team='two.labels'), demo.BAD_TEAM)):
            with self.subTest(phrase=phrase):
                with self.assertRaises(demo.DemoConfigError) as cm:
                    demo.check(settings)
                self.assertEqual(str(cm.exception), phrase)
                made = []
                with self.assertRaises(demo.DemoConfigError):
                    demo.start(settings, None, keys=lambda team: made.append(team))
                self.assertEqual(made, [], 'a key source was made for settings that cannot serve')
        self.assertIsNone(demo.check(demo_settings()))
        # with no owner application at all the demo still has its own
        self.assertIsNone(demo.check(demo_settings(owner_aud='')))


class DemoCase(RosterMixin, unittest.TestCase):
    def store(self):
        """The artifact store the listener serves: none here."""
        return None

    def setUp(self):
        self.lines = []
        self.roster = self.make_roster()
        self.lis = self.listen(self.store())
        self.addCleanup(self.close)
        self.assertTrue(self.lis.start())
        self.port = self.lis.port
        self.token = reviewer_token()
        # hub tokens, as a hub beside it has them: they are no credential here
        self.tokens = tempfile.mkdtemp(prefix='kit-hubdemo-')
        self.addCleanup(shutil.rmtree, self.tokens, True)
        auth.ensure_tokens(self.tokens)
        self.owner = auth.read_token(self.tokens, auth.OWNER)
        self.agent = auth.read_token(self.tokens, auth.AGENT)

    def listen(self, store):
        """A demo listener over self.roster and `store`, with the test's keys and clock."""
        return demo.start(demo_settings(), self.roster, store=store,
                          log=lambda level, text: self.lines.append((level, text)),
                          keys=keys_for, now=lambda: ak.NOW)

    def close(self):
        self.lis.close_door()
        self.assertTrue(self.lis.join(TIMEOUT), 'a handler thread outlived its listener')

    def ask(self, method, path, headers=(), token=True, body=b'{}'):
        """`method` `path` as a browser on the demo's public name would send it, with the
        reviewer's token unless token=False: a POST carries the JSON `body` and an https Origin
        that names its Host, so only the gate or routing can refuse it."""
        headers = list(headers)
        if token:
            headers.append((tunnel.HEADER, self.token))
        if method != 'POST':
            return send(self.port, method, path, headers)
        host = '%s:%d' % (httpd.LOOPBACK, self.port)
        return send(self.port, 'POST', path, [('Content-Type', 'application/json'),
                                              ('Origin', 'https://' + host)] + headers, body)

    def access(self):
        return [t for level, t in self.lines if level == 'access']


class RoutesTest(DemoCase):
    def test_health_and_the_page_answer_a_reviewer(self):
        r = self.ask('GET', demo.HEALTH_PATH)
        self.assertEqual((r.status, r.json()), (200, {'ok': True}))
        r = self.ask('GET', demo.PAGE_PATH)
        self.assertEqual((r.status, r.body), (200, demo.PAGE))
        self.assertEqual(r.header('Content-Type'), ['text/html; charset=utf-8'])
        self.assertIsNone(self.lis.api)
        self.assertEqual(self.access(), ['127.0.0.1 GET %s 200 reviewer' % demo.HEALTH_PATH,
                                         '127.0.0.1 GET %s 200 reviewer' % demo.PAGE_PATH])

    def test_every_path_needs_the_token_and_no_hub_credential_stands_in(self):
        creds = ([], [bearer(self.owner)], [bearer(self.agent)],
                 [(tunnel.HEADER, ak.token(ak.KEY_A))],                  # the owner's login
                 [(tunnel.HEADER, reviewer_token(STRANGER_EMAIL))])
        for method, path in (('GET', demo.HEALTH_PATH), ('GET', demo.PAGE_PATH),
                             ('GET', api.BASE + '/health'), ('POST', api.BASE + '/todos'),
                             ('GET', '/x')):
            for headers in creds:
                with self.subTest(method=method, path=path, cred=headers[:1]):
                    r = self.ask(method, path, headers, token=False)
                    self.assertEqual((r.status, r.code()), (403, 'forbidden'))
                    self.assertEqual(r.json()['error']['field'], 'access')
        self.assertEqual({line.rsplit(' ', 1)[1] for line in self.access()}, {'-'})

    def test_a_removed_reviewer_is_refused_on_the_next_request(self):
        self.assertEqual(self.ask('GET', demo.PAGE_PATH).status, 200)
        self.roster.remove(REVIEWER_NAME)
        self.assertEqual(self.ask('GET', demo.PAGE_PATH).status, 403)

    def test_every_hub_route_is_a_404_for_a_reviewer_whatever_else_comes_with_it(self):
        hub_paths = [(r.method, filled(r.pattern)) for r in api.ROUTES]
        hub_paths += [('POST', httpd.PAIR_ROUTE), ('POST', httpd.UNPAIR_ROUTE),
                      ('POST', httpd.STOP_ROUTE), ('POST', httpd.STRONG_PAIR_ROUTE),
                      ('GET', httpd.PAIR_PATH + '?code=x1')]
        self.assertGreater(len(hub_paths), 50)
        creds = ([], [bearer(self.owner)], [bearer(self.agent)])
        for method, path in hub_paths:
            for headers in creds:
                with self.subTest(route='%s %s' % (method, path), cred=headers[:1]):
                    r = self.ask(method, path, headers)
                    self.assertEqual((r.status, r.code()), (404, 'not_found'))
        roles = {line.rsplit(' ', 1)[1] for line in self.access()}
        self.assertEqual(roles, {httpd.REVIEWER})
        self.assertEqual(len(self.access()), len(hub_paths) * len(creds))

    def test_any_other_path_is_a_404(self):
        for method, path in (('GET', '/x'), ('HEAD', demo.PAGE_PATH + 'index.html'),
                             ('POST', demo.HEALTH_PATH), ('POST', demo.PAGE_PATH)):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.ask(method, path).status, 404)


class ArtifactsTest(DemoCase):
    REPO = 'example.invalid/owner/game'
    PROJECTS = ['puzzlebox']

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
        self.assertEqual(self.access()[0],
                         '127.0.0.1 GET %s 200 %s' % (demo.DOWNLOAD_PATH, httpd.REVIEWER))

    def test_an_unknown_bad_or_missing_name_is_a_404(self):
        self.publish('1.0', b'one', 1765400000.0)
        for query in ('', '?project=puzzlebox', '?project=puzzlebox&version=9',
                      '?project=..&version=1.0', '?project=puzzlebox&version=..%2F..',
                      '?project=puzzlebox&version=con', '?project=PUZZLEBOX&version=1.0'):
            with self.subTest(query=query):
                r = self.ask('GET', demo.DOWNLOAD_PATH + query)
                self.assertEqual((r.status, r.code()), (404, 'not_found'))

    def test_the_page_lists_only_the_reviewers_own_projects(self):
        self.publish('1.0', b'one', 1765400000.0)
        self.publish('2.0', b'two', 1765400000.0, project='hiddenbox',
                     filename='hiddenbox-2.0.exe', repo=self.REPO + '-two')
        page = self.ask('GET', demo.PAGE_PATH).body.decode('utf-8')
        self.assertIn('<h2>puzzlebox</h2>', page)
        self.assertNotIn('hiddenbox', page)
        # the owner takes the project away: the next page has nothing for this reviewer
        self.roster.set_projects(REVIEWER_NAME, ['hiddenbox'])
        page = self.ask('GET', demo.PAGE_PATH).body.decode('utf-8')
        self.assertIn('<h2>hiddenbox</h2>', page)
        self.assertNotIn('puzzlebox', page)
        self.roster.set_projects(REVIEWER_NAME, [])
        self.assertEqual(self.ask('GET', demo.PAGE_PATH).body, demo.PAGE)

    def test_another_projects_download_is_the_unknown_names_404_and_opens_no_file(self):
        self.publish('2.0', b'two', 1765400000.0, project='hiddenbox',
                     filename='hiddenbox-2.0.exe')
        unknown = self.ask('GET', demo.DOWNLOAD_PATH + '?project=nobox&version=2.0')
        opened = []
        real = self.artifacts.open_payload
        with mock.patch.object(self.artifacts, 'open_payload',
                               side_effect=lambda *a: opened.append(a) or real(*a)):
            for method in ('GET', 'HEAD'):
                with self.subTest(method=method):
                    r = self.ask(method, demo.DOWNLOAD_PATH + '?project=hiddenbox&version=2.0')
                    self.assertEqual(r.status, 404)
                    if method == 'GET':
                        self.assertEqual((r.code(), r.body), (unknown.code(), unknown.body))
                    else:
                        self.assertEqual(r.body, b'')
        self.assertEqual(opened, [], 'a file of a project the reviewer may not see was opened')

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
        self.lis = self.listen(off)
        self.assertTrue(self.lis.start())
        self.port = self.lis.port
        self.assertEqual(self.ask('GET', demo.PAGE_PATH).body, demo.PAGE)
        r = self.ask('GET', demo.DOWNLOAD_PATH + '?project=puzzlebox&version=site-1')
        self.assertEqual(r.status, 404)

    def publish_site(self, version='site-1', entry='web/index.html'):
        site = io.BytesIO()
        with zipfile.ZipFile(site, 'w') as zf:
            zf.writestr(entry, b'<p>site</p>')
        self.publish(version, site.getvalue(), 1765400000.0, kind='site', entry=entry,
                     filename='site.zip')

    def reattach(self, view_host):
        """A fresh demo listener with the store attached as serve attaches it."""
        self.lis.close_door()
        self.lis.join(TIMEOUT)
        self.lis = self.listen(None)
        demo.attach(self.lis, self.artifacts, view_host)
        self.assertTrue(self.lis.start())
        self.port = self.lis.port

    def test_a_site_version_has_an_open_link_only_with_a_view_host(self):
        self.publish_site()
        self.publish('1.0', b'one', 1765400000.0)
        open_link = ('<a href="https://view.example.com/s/puzzlebox/site-1/web/index.html" '
                     'target="_blank" rel="noopener noreferrer">Open</a>')
        page = self.ask('GET', demo.PAGE_PATH).body.decode('utf-8')
        self.assertNotIn('>Open</a>', page)
        self.reattach('view.example.com')
        page = self.ask('GET', demo.PAGE_PATH).body.decode('utf-8')
        self.assertEqual(page.count('>Open</a>'), 1)        # the download version has none
        self.assertIn(open_link, page)
        self.assertIn('href="/download?project=puzzlebox&amp;version=site-1"', page)
        self.reattach(None)
        self.assertNotIn('>Open</a>', self.ask('GET', demo.PAGE_PATH).body.decode('utf-8'))

    def test_the_open_link_is_escaped(self):
        m = dict(project='a&b', version='1"x', kind='site', entry="<i>'.html", size=1,
                 created_at='2025-12-10T00:00:00Z', changes=[], filename='s.zip')
        page = demo._listing([('a&b', None, [m])], {}, 'view.example.com').decode('utf-8')
        self.assertIn('href="https://view.example.com/s/a&amp;b/1&quot;x/&lt;i&gt;&#x27;.html"',
                      page)
        self.assertNotIn('<i>', page)
        self.assertEqual(demo.site_url('v.example', 'p', '1'), 'https://v.example/s/p/1/')


class FeedbackTest(DemoCase):
    REPO = ArtifactsTest.REPO
    PROJECTS = ['puzzlebox']
    store = ArtifactsTest.store
    publish = ArtifactsTest.publish

    def setUp(self):
        DemoCase.setUp(self)
        self.publish('1.0', b'one', 1765400000.0)

    def send(self, text='The jump is floaty', **kw):
        body = dict(project='puzzlebox', version='1.0', text=text)
        body.update(kw)
        return self.ask('POST', demo.FEEDBACK_PATH,
                        body=json.dumps(body).encode('utf-8'))

    def test_a_reviewer_sends_feedback_and_sees_it_escaped_never_as_markup(self):
        r = self.send('<script>alert(1)</script> & <b>bold</b>')
        self.assertEqual(r.status, 200)
        self.assertEqual(r.json()['entry']['n'], 1)
        page = self.ask('GET', demo.PAGE_PATH).body.decode('utf-8')
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt; &amp; &lt;b&gt;bold&lt;/b&gt;', page)
        self.assertNotIn('<script>alert', page)
        self.assertNotIn('<b>', page)
        self.assertIn('data-project="puzzlebox" data-version="1.0"', page)
        self.assertIn('<script src="%s" defer></script>' % demo.SCRIPT_PATH, page)
        [kept] = feedback.entries(self.artifacts.root, 'puzzlebox')
        self.assertEqual((kept['reviewer'], kept['text']),
                         (REVIEWER_NAME, '<script>alert(1)</script> & <b>bold</b>'))
        r = self.ask('GET', demo.SCRIPT_PATH)
        self.assertEqual((r.status, r.body), (200, demo.SCRIPT))
        self.assertEqual(r.header('Content-Type'), [httpd.CONTENT_TYPES['.js']])

    def test_another_reviewers_feedback_is_not_shown(self):
        feedback.Feedback(self.artifacts).post('puzzlebox', '1.0', 'reviewer-zzzzzz', 'theirs')
        self.assertEqual(self.send('mine').status, 200)
        page = self.ask('GET', demo.PAGE_PATH).body.decode('utf-8')
        self.assertIn('mine', page)
        self.assertNotIn('theirs', page)

    def test_an_extra_key_a_file_among_them_or_a_bad_text_is_400(self):
        for body, field in ((dict(file='aGk='), 'body'), (dict(text=''), 'text'),
                            (dict(text='a‮b'), 'text'), (dict(text=['x']), 'text')):
            with self.subTest(body=body):
                r = self.send(**body)
                self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                                 (400, 'invalid', field))
        r = self.ask('POST', demo.FEEDBACK_PATH, body=b'["x"]')
        self.assertEqual((r.status, r.json()['error']['field']), (400, 'body'))
        self.assertEqual(feedback.entries(self.artifacts.root, 'puzzlebox'), [])

    def test_another_project_or_an_unknown_version_is_the_downloads_404(self):
        self.publish('2.0', b'two', 1765400000.0, project='hiddenbox',
                     filename='hiddenbox-2.0.exe')
        for kw in (dict(project='hiddenbox', version='2.0'), dict(version='9.9'),
                   dict(project='nobox')):
            with self.subTest(**kw):
                r = self.send(**kw)
                self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertFalse(os.path.exists(os.path.join(self.artifacts.root, feedback.FOLDER)))

    def test_the_day_bound_is_429_and_a_full_version_409(self):
        with mock.patch.object(feedback, 'MAX_PER_DAY', 1):
            self.assertEqual(self.send().status, 200)
            r = self.send()
            self.assertEqual((r.status, r.code()), (429, httpd.BUSY))
            self.assertTrue(int(r.header('Retry-After')[0]) > 0)
        with mock.patch.object(feedback, 'MAX_ENTRIES', 1):
            r = self.send()
            self.assertEqual((r.status, r.code(), r.json()['error']['field']),
                             (409, 'conflict', 'version'))

    def test_a_store_fault_is_503_with_the_fixed_words_and_the_page_still_serves(self):
        self.assertEqual(self.send().status, 200)
        path = os.path.join(self.artifacts.root, feedback.FOLDER, 'puzzlebox',
                            '1.0' + feedback.SUFFIX)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{torn')
        r = self.send('again')
        self.assertEqual((r.status, r.code()), (503, 'store'))
        self.assertEqual(r.json()['error']['message'], demo.FEEDBACK_SAYS)
        r = self.ask('GET', demo.PAGE_PATH)
        self.assertEqual(r.status, 200)
        self.assertIn('<h2>puzzlebox</h2>', r.body.decode('utf-8'))

    def test_the_admin_feedback_route_is_never_here_and_no_store_has_no_feedback_route(self):
        r = self.ask('GET', api.BASE + '/demo/feedback?project=puzzlebox')
        self.assertEqual((r.status, r.code()), (404, 'not_found'))
        self.assertEqual(sorted(demo._routes(None)),
                         sorted([('GET', demo.HEALTH_PATH), ('GET', demo.PAGE_PATH),
                                 ('GET', demo.DOWNLOAD_PATH), ('HEAD', demo.DOWNLOAD_PATH)]))


class CredentialsTest(DemoCase):
    def test_no_credential_reaches_the_log_or_an_answer(self):
        cookie = ('Cookie', '%s=%s' % (auth.cookie_name(self.port), MARKS[0]))
        authorization = ('Authorization', 'Bearer ' + MARKS[1])
        said = []
        for token in (False, True):
            headers = [cookie, authorization]
            if not token:
                headers.append((tunnel.HEADER, MARKS[2]))
            for method, path in (('GET', demo.HEALTH_PATH), ('GET', demo.PAGE_PATH),
                                 ('GET', api.BASE + '/health'), ('POST', api.BASE + '/todos'),
                                 ('GET', '/x?%s' % MARKS[1])):
                r = self.ask(method, path, headers, token=token)
                said.append(json.dumps([r.headers, r.body.decode('utf-8')]))
        self.assertEqual(len(self.access()), 10)
        for mark in MARKS + (self.token, REVIEWER_EMAIL, 'example.invalid'):
            for text in said + [t for _, t in self.lines]:
                self.assertNotIn(mark, text)


if __name__ == '__main__':
    unittest.main()
