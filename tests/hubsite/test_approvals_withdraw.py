"""POST /approvals/{id}/delete and `hub.py approvals withdraw`: the requester takes back a pending
approval request (docs/hub-approvals.md "approvals/A-NNN"). Beside tests/ownerfiles/test_approvals_op.py."""
import datetime
from unittest import mock

from kitlib.ownerfiles import approvals
from kitlib.hubsite import api
from kitlib.hubsite.api import AGENT, OWNER
from tests.hubsite import test_api, test_hub_cli

KEY = 'k' * 64
URL = 'https://github.com/o/r'
REPO = approvals.repo_id(URL)    # what the document stores
FILES = [{'path': 'x.md', 'base_blob': None, 'content': 'x\n'}]


def doc(now, status=None):
    d = approvals.new_doc(URL, 'a draft', 'a' * 40, FILES, now)
    if status == 'approved':
        d.update(status='approved', decision='approve', decided_at=now.isoformat())
    return d


class WithdrawRouteTest(test_api.ApiCase):
    NOW = datetime.datetime.fromisoformat(test_api.NOW)

    def setUp(self):
        super().setUp()
        # URL is the configured repository alpha, whose coordinator session is alpha-coord
        self.names = {REPO: 'alpha'}
        self.api = api.Api(self.store, clock=test_api.CLOCK, session_keys=lambda: {'alpha-coord'},
                           repo_name=self.names.get, coordinators=lambda: {'alpha-coord': 'alpha'})

    def seed(self, created=None, status=None):
        return self.store.add('approvals', doc(created or self.NOW, status)).id

    def delete(self, doc_id, **body):
        return '/approvals/%s/delete' % doc_id, AGENT, dict({'from': 'alpha', 'if_version': 1}, **body)

    def test_a_pending_approval_is_withdrawn_and_leaves_the_snapshot(self):
        doc_id = self.seed()
        path, role, body = self.delete(doc_id)
        obj = self.ok('POST', path, role, body)
        self.assertEqual((obj['id'], obj['deleted']), (doc_id, True))
        self.assertIsNone(self.store.get('approvals', doc_id))
        cols = self.ok('GET', '/snapshot', OWNER)['collections']
        self.assertNotIn(doc_id, cols.get('approvals') or {})

    def test_a_stale_version_is_refused_and_writes_nothing(self):
        path, role, body = self.delete(self.seed(), if_version=7)
        self.refused('conflict', 'if_version', 'POST', path, role, body)

    def test_the_version_is_required(self):
        path, role, body = self.delete(self.seed())
        del body['if_version']
        self.refused('invalid', 'if_version', 'POST', path, role, body)

    def test_another_requester_is_refused(self):
        for who in ('someone', 'pm', ''):
            with self.subTest(claimed=who):
                path, role, body = self.delete(self.seed(), **{'from': who})
                self.refused('invalid' if not who else 'forbidden', 'from', 'POST', path, role, body)

    def test_a_coordinator_session_of_its_repository_withdraws_it(self):
        path, role, body = self.delete(self.seed(), **{'from': 'alpha-coord'})
        self.assertEqual(self.ok('POST', path, role, body)['deleted'], True)

    def test_a_repository_with_no_configured_coordinator_is_refused_for_every_key(self):
        # the approval's repository names no configured one: no agent withdraws it, the owner does
        self.names.clear()
        doc_id = self.seed()
        for who in ('alpha', 'alpha-coord', 'pm'):
            with self.subTest(claimed=who):
                path, role, body = self.delete(doc_id, **{'from': who})
                obj = self.refused('forbidden', 'from', 'POST', path, role, body)
                self.assertIn('has no coordinator', obj['error']['message'])
        self.assertIsNotNone(self.store.get('approvals', doc_id))

    def test_a_decided_approval_is_not_withdrawn(self):
        decided = self.seed(status='approved')
        path, role, body = self.delete(decided)
        self.refused('conflict', 'status', 'POST', path, role, body)
        # decided, then expired: still the owner's record
        old = self.NOW - datetime.timedelta(seconds=approvals.APPROVAL_LIFE_S + 60)
        lapsed = self.seed(created=old, status='approved')
        path, role, body = self.delete(lapsed)
        self.refused('conflict', 'status', 'POST', path, role, body)
        self.assertIsNotNone(self.store.get('approvals', lapsed))

    def test_an_expired_undecided_approval_is_withdrawn(self):
        # the PM's ruling: an expiry keeps the record's block, and the withdrawal drops it
        old = self.seed(created=self.NOW - datetime.timedelta(seconds=approvals.PENDING_TTL_S + 60))
        path, role, body = self.delete(old)
        self.assertEqual(self.ok('POST', path, role, body)['deleted'], True)
        self.assertIsNone(self.store.get('approvals', old))

    def test_the_owner_has_no_route_of_its_own(self):
        path, _role, body = self.delete(self.seed())
        self.refused('forbidden', 'role', 'POST', path, OWNER, body)


class ExtraSessionTest(test_api.ApiCase):
    """An extra session of the repository (`by` its coordinator) is none of its coordinator
    sessions: its `from` is refused for withdraw and supersede; the main coordinator's passes
    (docs/hub-approvals.md "approvals/A-NNN")."""
    NOW = WithdrawRouteTest.NOW
    seed, delete = WithdrawRouteTest.seed, WithdrawRouteTest.delete

    def setUp(self):
        super().setUp()
        self.names = {REPO: 'alpha'}
        sessions = mock.patch.object(api, '_launcher_entries', lambda: [
            ('alpha-coord', {'agent': True, 'repo': 'alpha'}),
            ('alpha-extra', {'agent': True, 'repo': 'alpha', 'by': 'alpha-coord'})])
        sessions.start()
        self.addCleanup(sessions.stop)
        self.api = api.Api(self.store, clock=test_api.CLOCK,
                           session_keys=lambda: {'alpha-coord', 'alpha-extra'},
                           repo_name=self.names.get)

    def supersede(self, doc_id, who):
        return ('/approvals/%s/supersede' % doc_id, AGENT,
                {'from': who, 'by': self.seed(), 'if_version': 1})

    def test_an_extra_is_refused_and_the_main_coordinator_passes(self):
        pending, decided = self.seed(), self.seed(status='approved')
        for verb, args in (('withdraw', lambda who: self.delete(pending, **{'from': who})),
                           ('supersede', lambda who: self.supersede(decided, who))):
            with self.subTest(verb=verb):
                path, role, body = args('alpha-extra')
                self.refused('forbidden', 'from', 'POST', path, role, body)
                path, role, body = args('alpha-coord')
                self.ok('POST', path, role, body)


class WithdrawVerbTest(test_hub_cli.VerbCase):
    def setUp(self):
        super().setUp()
        now = datetime.datetime.now(datetime.timezone.utc)
        self.assertEqual(self.hub.store.add('approvals', doc(now)).id, 'A-001')
        # URL is the configured repository alpha: its coordinator is keyed by that name
        self.hub.api.repo_name = {REPO: 'alpha'}.get
        self.hub.api.coordinators = dict

    def test_withdraw_prints_withdrawn_and_the_list_drops_it(self):
        err = self.refused('approvals', 'withdraw', 'A-001', '--from', 'alpha', '--if-version', '9')
        self.assertTrue(err.startswith('REFUSED conflict: '), err)
        for other in ('other', 'pm'):
            err = self.refused('approvals', 'withdraw', 'A-001', '--from', other, '--if-version', '1')
            self.assertTrue(err.startswith('REFUSED forbidden: '), err)
        self.assertEqual(self.ok('approvals', 'withdraw', 'A-001', '--from', 'alpha',
                                 '--if-version', '1'), ['WITHDRAWN A-001'])
        self.assertEqual(self.ok('approvals'), [])

    def test_from_and_a_version_are_required(self):
        for argv in (('approvals', 'withdraw', 'A-001', '--if-version', '1'),
                     ('approvals', 'withdraw', 'A-001', '--from', 'pm')):
            code, out, _err = self.run_cli(*(argv + ('--port', self.port)))
            self.assertEqual((code, out), (2, ''), argv)
