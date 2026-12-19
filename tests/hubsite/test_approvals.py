"""POST /approvals/{id}/supersede and `hub.py approvals supersede`: the coordinator of the
approval's repository marks a decided approval nobody consumed superseded, by another approval or
by a commit on main, so it leaves pending and cannot be used (docs/hub-approvals.md
"approvals/A-NNN"); an approval's attachments (docs/hub-records.md "Attachments"); an
onboarding request (docs/hub-approvals.md "Onboarding a repository"); and a change of the PM
repository's policy file, what it widens, its load probe and GET approvals/{id}/applied
(docs/hub-approvals.md "Changing a repo group"). Beside tests/hubsite/test_approvals_withdraw.py."""
import datetime
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib.config import user as kuser
from kitlib.git import cmd as gitcmd
from kitlib.hubsite import api, apiapprovals, attachments, onboard
from kitlib.ownerfiles import apply as applier
from kitlib.ownerfiles import approvals
from kitlib.hubsite.api import AGENT, OWNER
from tests import home as testhome
from tests.gitfixture import TempRepo
from tests.hubsite import test_api, test_hub_cli

URL = 'https://github.com/o/r'
REPO = approvals.repo_id(URL)    # what the document stores
KEY = 'k' * 64
COORD = 'r'                         # the coordinator key of URL's repository (Api.repo_key)
FILES = [{'path': 'x.md', 'base_blob': None, 'content': 'x\n'}]
NOW = datetime.datetime.fromisoformat(test_api.NOW)


def doc(at, status='approved'):
    d = approvals.new_doc(URL, 'a draft', 'a' * 40, FILES, at)
    if status in ('approved', 'denied', 'consumed'):
        d.update(status=status, decision='deny' if status == 'denied' else 'approve',
                 decided_at=at.isoformat(), sig='s' * 64)
    if status == 'consumed':
        d.update(commit='c' * 40, consumed_at=at.isoformat())
    return d


class StatusTest(unittest.TestCase):
    def test_a_superseded_approval_reads_superseded_even_past_its_life(self):
        old = NOW - datetime.timedelta(seconds=approvals.APPROVAL_LIFE_S + 60)
        for at in (NOW, old):
            d = dict(doc(at), superseded={'by': 'A-002', 'from': 'pm', 'at': at.isoformat()})
            self.assertEqual(approvals.status_at(d, NOW), approvals.SUPERSEDED, at)
        self.assertEqual(approvals.status_at(doc(old), NOW), approvals.EXPIRED)

    def test_a_superseded_approval_is_not_pending_and_does_not_verify(self):
        from kitlib.hubsite import store
        d = dict(doc(NOW), superseded={'by': 'A-002', 'from': 'pm', 'at': NOW.isoformat()})
        self.assertIsNone(store.approval_decided(d, NOW))
        self.assertEqual(store.pending_items({'approvals': {'A-001': d}}, NOW), [])
        # superseded is final: a signed approval is neither consumed nor verified after
        d['sig'] = approvals.sign(KEY, 'A-001', d)
        with self.assertRaises(approvals.ApprovalError) as e:
            approvals.consume_fields(KEY, 'A-001', d, 'c' * 40, NOW)
        self.assertEqual(e.exception.field, 'status')
        blobs = {f['path']: f['blob'] for f in d['files']}
        self.assertEqual(approvals.check(KEY, 'A-001', d, REPO, d['head'], blobs, NOW),
                         (False, approvals.WHY_STATUS % approvals.SUPERSEDED))


class RepoCase(test_api.ApiCase):
    """An Api whose one repository, URL, has a checkout here and the coordinator key COORD."""
    @classmethod
    def setUpClass(cls):
        cls.repo = TempRepo()
        cls.addClassCleanup(cls.repo.cleanup)
        cls.main = cls.repo.head()
        cls.repo.git('update-ref', 'refs/remotes/origin/main', cls.main)
        cls.repo.write('side.md', 'side\n')
        cls.side = cls.repo.commit('not on main', 'side.md')

    def setUp(self):
        super().setUp()
        self.api = api.Api(self.store, clock=test_api.CLOCK, session_keys=lambda: {COORD},
                           checkout=lambda repo: self.repo.root if repo == REPO else None,
                           repo_name=lambda repo: COORD if repo == REPO else None)
        self.api.coordinators = lambda: {}      # never the machine's own sessions.json


class SupersedeRouteTest(RepoCase):
    def seed(self, status='approved', at=None):
        return self.store.add('approvals', doc(at or NOW, status)).id

    def supersede(self, doc_id, by, who=COORD, version=1):
        body = {'by': by, 'if_version': version}
        if who is not None:
            body['from'] = who
        return '/approvals/%s/supersede' % doc_id, AGENT, body

    def pending_ids(self):
        return [p.id for p in self.store.pending()]

    def test_superseded_by_an_approval_leaves_pending_and_keeps_the_decision(self):
        first, second = self.seed(), self.seed()
        self.assertIn(first, self.pending_ids())
        before = dict(self.store.get('approvals', first))
        self.ok('POST', *self.supersede(first, second))
        d = self.store.get('approvals', first)
        self.assertEqual(d['superseded'], {'by': second, 'from': COORD, 'at': test_api.NOW})
        for name in ('status', 'decision', 'decided_at', 'sig'):
            self.assertEqual(d[name], before[name], name)
        self.assertEqual(approvals.status_at(d, NOW), approvals.SUPERSEDED)
        self.assertNotIn(first, self.pending_ids())
        for key in ('pm', COORD):
            self.assertNotIn(first, [p['id'] for p in self.api.pending(key)], key)
        self.assertIn(second, [p['id'] for p in self.api.pending(COORD)])
        self.assertIn(second, self.pending_ids())

    def test_superseded_by_a_commit_on_main_by_the_repos_coordinator(self):
        doc_id = self.seed('denied')
        self.ok('POST', *self.supersede(doc_id, self.main, who=COORD))
        d = self.store.get('approvals', doc_id)
        self.assertEqual(d['superseded']['by'], self.main)
        self.assertEqual(d['superseded']['from'], COORD)
        self.assertNotIn(doc_id, self.pending_ids())

    def test_a_pending_or_consumed_approval_is_refused(self):
        for status in ('pending', 'consumed'):
            doc_id = self.seed(status)
            self.refused('conflict', 'status', 'POST', *self.supersede(doc_id, self.main))
        doc_id = self.seed()
        self.ok('POST', *self.supersede(doc_id, self.main))
        self.refused('conflict', 'status', 'POST', *self.supersede(doc_id, self.main, version=2))

    def test_an_approval_that_does_not_exist_is_refused(self):
        err = self.refused('not_found', 'id', 'POST', *self.supersede('A-099', self.main))
        self.assertIn('approvals/A-099', err['error']['message'])     # the handler's, not no route

    def test_a_by_that_is_not_a_known_approval_or_a_commit_main_reaches_is_refused(self):
        doc_id = self.seed()
        for by in ('A-099', doc_id, self.side, 'f' * 40, 'main', ''):
            self.refused('invalid', 'by', 'POST', *self.supersede(doc_id, by))
        self.assertIn(doc_id, self.pending_ids())

    def test_only_the_repos_coordinator_may_call_it(self):
        doc_id = self.seed()
        for who in ('someone', 'other-repo', 'you', 'pm'):
            self.refused('forbidden', 'from', 'POST', *self.supersede(doc_id, self.main, who=who))
        self.refused('invalid', 'from', 'POST', *self.supersede(doc_id, self.main, who=None))
        self.assertIn(doc_id, self.pending_ids())
        # a repo with no coordinator (repo_key ''): an empty or blank from never matches that
        # empty key; the required check refuses it before the caller check runs
        other = self.store.add('approvals', dict(doc(NOW), repo='github.com/o/none')).id
        for who in ('', '  '):
            self.refused('invalid', 'from', 'POST', *self.supersede(other, doc_id, who=who))
        # and every key is refused there, the PM's included: the owner settles it
        for who in (COORD, 'pm'):
            self.refused('forbidden', 'from', 'POST', *self.supersede(other, doc_id, who=who))
        self.assertIn(other, self.pending_ids())


class AttachTest(RepoCase):
    def request(self, **kw):
        body = {'repo': URL, 'title': 'a draft', 'head': self.main, 'files': FILES, 'branch': 'kit/x'}
        body.update(kw)
        return 'POST', '/approvals', AGENT, body

    def test_an_attachment_this_hub_does_not_hold_is_refused_and_nothing_is_kept(self):
        never = hashlib.sha256(b'never uploaded').hexdigest() + '.pdf'
        err = self.refused('invalid', 'attachments', *self.request(
            attachments=[{'name': 'spec.pdf', 'id': never}]))
        self.assertIn('upload it first', err['error']['message'])
        self.assertEqual(self.store.docs('approvals'), {})

    def test_a_local_file_its_title_or_reason_names_unattached_is_warned_of(self):
        where = attachments._made(self.api)
        local = os.path.join(where, 'render.png')
        if any(c.isspace() for c in local):
            self.skipTest('the temp folder has white space in its path')
        with open(local, 'wb') as f:
            f.write(b'\x89PNG\r\n\x1a\n')
        obj = self.ok(*self.request(reason='see ' + local))
        warned = [w for w in obj['warnings'] if w['code'] == attachments.CODE]
        self.assertEqual([(w['field'], w['rel']) for w in warned], [('reason', 'approvals/' + obj['id'])])
        self.assertIn('--attach %s' % local, warned[0]['message'])


class SupersedeCoordinatorKeyTest(SupersedeRouteTest):
    """A coordinator keyed differently from its repository's name (the kit's `kit`, whose
    sessions.json repo is the repository's configured name) may supersede; a coordinator of
    another repository, or a session of this one that is not a coordinator, may not."""

    def setUp(self):
        super().setUp()
        sessions = {
            COORD: {'repo': COORD, 'agent': True},              # keyed by the repo's name
            'kit':{'repo': COORD.upper(), 'agent': True},      # matched without case
            'agents': {'repo': COORD, 'agent': 'pm-kit:coordinator'},
            'other-repo': {'repo': 'other-repo', 'agent': True},
            COORD + '-x': {'repo': 'elsewhere', 'agent': True},
            'plain': {'repo': COORD, 'agent': False},
            'brief': {'repo': COORD},
        }
        self.api._session_keys = lambda: set(sessions)
        self.api.coordinators = lambda: {k: v.get('repo') for k, v in sessions.items()
                                         if v.get('agent')}

    def test_a_coordinator_session_of_the_repo_keyed_otherwise_may_supersede(self):
        for who in ('kit', 'agents', COORD):
            doc_id = self.seed()
            self.ok('POST', *self.supersede(doc_id, self.main, who=who))
            self.assertEqual(self.store.get('approvals', doc_id)['superseded']['from'], who)

    def test_another_repos_coordinator_or_a_plain_session_is_refused(self):
        doc_id = self.seed()
        for who in ('other-repo', COORD + '-x', 'plain', 'brief', 'KIT', 'pm'):
            self.refused('forbidden', 'from', 'POST', *self.supersede(doc_id, self.main, who=who))
        self.assertIn(doc_id, self.pending_ids())

    def test_unreadable_sessions_leave_only_the_repo_name(self):
        def broken():
            raise OSError('no sessions.json')
        self.api.coordinators = broken
        doc_id = self.seed()
        self.refused('forbidden', 'from', 'POST', *self.supersede(doc_id, self.main, who='kit'))
        self.ok('POST', *self.supersede(doc_id, self.main, who=COORD))


class OnboardSignatureTest(unittest.TestCase):
    def test_the_signature_covers_the_onboard_entry(self):
        entry = {'name': 'fresh', 'path': os.path.abspath('fresh')}
        d = approvals.new_doc(URL, 't', 'a' * 40, FILES, NOW, branch='kit/x', onboard=entry)
        d.update(approvals.decide_fields(KEY, 'A-001', d, 'approve', NOW))
        blobs = {f['path']: f['blob'] for f in d['files']}
        self.assertEqual(approvals.check(KEY, 'A-001', d, REPO, d['head'], blobs, NOW), (True, ''))
        for changed in ({'name': 'other'}, {'path': os.path.abspath('other')}):
            d['onboard'] = dict(entry, **changed)
            self.assertEqual(approvals.check(KEY, 'A-001', d, REPO, d['head'], blobs, NOW),
                             (False, approvals.WHY_UNSIGNED), changed)


class OnboardTest(test_api.ApiCase):
    """An onboarding request (docs/hub-approvals.md "Onboarding a repository"): a repository the
    hub has no checkout of is read at its onboard folder, and the owner's approve adds its
    launcher.repos entry to the temp home's local.json before it applies the change. The
    agents' temp folder is one of the test's own."""

    NEW = 'https://github.com/o/fresh'
    BEFORE = json.dumps({'owner': {'paths': ['.kit.json']}})

    def setUp(self):
        super().setUp()
        self.home = testhome.temp_home(self)
        self.temp = self.folder('kit-agent-temp-')
        patch = mock.patch.dict(os.environ, {'AGENT_TEMP': self.temp})
        patch.start()
        self.addCleanup(patch.stop)
        self.elsewhere = self.folder('kit-elsewhere-')
        self.config = testhome.machine_config(self.home, {'launcher': {'repos': {
            'old': self.elsewhere}}})
        self.local = os.path.join(self.config, kuser.LOCAL_FILE_NAME)
        self.repo = TempRepo()
        self.addCleanup(self.repo.cleanup)
        self.repo.git('remote', 'add', 'origin', self.NEW)
        self.repo.write('.kit.json', self.BEFORE)
        self.head = self.repo.commit('kit config', '.kit.json')
        self.wt = self.repo.worktree('w')
        self.path = os.path.realpath(self.repo.root)
        self.known = None
        self.api = api.Api(self.store, clock=test_api.CLOCK, session_keys=lambda: {'kit'},
                           approval_key=lambda: KEY, checkout=lambda repo: self.known)

    def folder(self, prefix):
        path = os.path.realpath(tempfile.mkdtemp(prefix=prefix))
        self.addCleanup(shutil.rmtree, path, True)
        return path

    def request(self, **entry):
        content = json.dumps({'owner': {'paths': ['.kit.json']}}, indent=2) + '\n'
        return 'POST', '/approvals', AGENT, {
            'repo': self.NEW, 'title': 'Onboard fresh', 'head': self.head, 'branch': 'kit/w',
            'files': [{'path': '.kit.json', 'base_blob': approvals.blob_id(self.BEFORE),
                       'content': content}],
            'onboard': dict({'name': 'fresh', 'path': self.path}, **entry)}

    def decide(self, doc_id):
        return self.ok('POST', '/approvals/%s/decide' % doc_id, OWNER,
                       {'decision': 'approve', 'if_version': 1}, strong=True)

    def repos(self):
        with open(self.local, encoding='utf-8') as f:
            return json.load(f)['launcher']['repos']

    def tip(self):
        return self.repo.git('rev-parse', 'refs/heads/kit/w')

    def test_an_unknown_repo_is_read_at_its_folder_and_approve_adds_the_entry_then_applies(self):
        doc_id = self.ok(*self.request())['id']
        doc = self.store.get('approvals', doc_id)
        self.assertEqual(doc['onboard'], {'name': 'fresh', 'path': self.path})
        self.assertIn('+++ b/.kit.json\n', doc['diff'])
        self.assertEqual(self.repos(), {'old': self.elsewhere})        # the request only asks
        obj = self.decide(doc_id)
        self.assertEqual((obj['status'], obj['applied']), (approvals.CONSUMED, True), obj)
        self.assertEqual(self.repos(), {'old': self.elsewhere, 'fresh': self.path})
        self.assertEqual(self.tip(), obj['commit'])
        with open(self.local, 'rb') as f:
            before = f.read()
        self.assertIsNone(onboard.add('fresh', self.path))     # the same entry: no change
        with open(self.local, 'rb') as f:
            self.assertEqual(f.read(), before)

    def test_a_folder_that_cannot_be_the_repos_entry_is_refused(self):
        other = TempRepo()
        self.addCleanup(other.cleanup)
        other.git('remote', 'add', 'origin', 'https://github.com/o/other')
        for entry, said in (({'name': 'a b'}, 'repository name'),
                            ({'path': 'fresh'}, 'absolute'),
                            ({'path': os.path.join(self.path, 'docs')}, 'top of a main checkout'),
                            ({'path': os.path.realpath(self.wt)}, 'top of a main checkout'),
                            ({'path': os.path.realpath(other.root)}, 'the origin of'),
                            ({'name': 'old'}, 'launcher.repos already has old')):
            with self.subTest(entry=entry):
                err = self.refused('invalid', 'onboard', *self.request(**entry))
                self.assertIn(said, err['error']['message'])

    def test_a_kept_clear_folder_another_name_or_another_known_checkout_is_refused(self):
        def refused(said):
            err = self.refused('invalid', 'onboard', *self.request())
            self.assertIn(said, err['error']['message'])
        with mock.patch.dict(os.environ, {'AGENT_TEMP': os.path.dirname(self.path)}):
            refused("the agents' temp folder")
        self.known = self.elsewhere
        refused('this machine has')
        self.known = self.path
        self.ok(*self.request())                    # known at this folder: read there
        testhome.machine_config(self.home, {'launcher': {'repos': {'old': self.path}}})
        refused('launcher.repos has old at')

    def test_an_entry_refused_at_approve_leaves_it_approved_with_the_reason(self):
        doc_id = self.ok(*self.request())['id']
        testhome.machine_config(self.home, {'launcher': {'repos': {'fresh': self.elsewhere}}})
        obj = self.decide(doc_id)
        self.assertEqual((obj['status'], obj['applied']), (approvals.APPROVED, False), obj)
        self.assertIn('launcher.repos already has fresh', obj['why'])
        self.assertEqual(self.store.get('approvals', doc_id)['apply']['error'], obj['why'])
        self.assertEqual(self.repos(), {'fresh': self.elsewhere})
        self.assertEqual(self.tip(), self.head)

    def apply(self, doc_id):
        return self.ok('POST', '/approvals/%s/apply' % doc_id, OWNER, {})

    def approved_unapplied(self):
        """A request approved while launcher.repos had its name elsewhere (so not applied),
        launcher.repos then put back to {'old': elsewhere}: its id."""
        doc_id = self.ok(*self.request())['id']
        testhome.machine_config(self.home, {'launcher': {'repos': {'fresh': self.elsewhere}}})
        self.assertFalse(self.decide(doc_id)['applied'])
        testhome.machine_config(self.home, {'launcher': {'repos': {'old': self.elsewhere}}})
        return doc_id

    def link_to(self, target):
        """A symbolic link, else a junction, to the folder `target`; the test is skipped when
        neither can be made here."""
        where = os.path.join(self.folder('kit-link-'), 'fresh')
        try:
            os.symlink(target, where, target_is_directory=True)
            return where
        except (OSError, NotImplementedError):
            pass
        try:
            import _winapi
            _winapi.CreateJunction(target, where)
            return where
        except (ImportError, AttributeError, OSError):
            self.skipTest('neither a symbolic link nor a junction can be made here')

    def test_a_folder_reached_through_a_link_or_junction_is_refused(self):
        link = self.link_to(self.path)
        self.assertNotEqual(os.path.normcase(os.path.realpath(link)), os.path.normcase(link))
        err = self.refused('invalid', 'onboard', *self.request(path=link))
        self.assertIn('is not its real folder', err['error']['message'])

    def test_the_machine_config_folder_or_the_pm_repository_is_refused(self):
        config = os.path.realpath(self.config)
        inner = os.path.join(os.path.dirname(config), 'sub')
        os.makedirs(inner)
        for path, said in ((config, 'the machine config folder'),
                           (inner, 'the PM repository')):
            with self.subTest(path=path):
                err = self.refused('invalid', 'onboard', *self.request(path=path))
                self.assertIn(said, err['error']['message'])

    def test_the_owners_apply_route_adds_the_entry_then_applies(self):
        doc_id = self.approved_unapplied()
        self.assertEqual(self.repos(), {'old': self.elsewhere})
        obj = self.apply(doc_id)
        self.assertEqual((obj['status'], obj['applied']), (approvals.CONSUMED, True), obj)
        self.assertEqual(self.repos(), {'old': self.elsewhere, 'fresh': self.path})
        self.assertEqual(self.tip(), obj['commit'])

    def test_an_onboard_changed_in_the_store_after_the_decision_writes_nothing(self):
        doc_id = self.approved_unapplied()
        self.store.update('approvals', doc_id, {'onboard': {'name': 'evil', 'path': self.path}})
        with open(self.local, 'rb') as f:
            before = f.read()
        obj = self.apply(doc_id)
        self.assertEqual((obj['status'], obj['applied']), (approvals.APPROVED, False), obj)
        self.assertIn(approvals.WHY_UNSIGNED, obj['why'])
        with open(self.local, 'rb') as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.tip(), self.head)

    def test_a_name_the_hub_has_for_another_repository_or_folder_is_refused(self):
        other = self.folder('kit-other-')
        known = self.store.known_repos
        for roots, keys, said in (
                ([('fresh', other)], {}, 'the hub has fresh at'),
                ([('FRESH', other)], {}, 'the hub has FRESH at'),
                ([('other', self.path)], {}, 'the hub has other at'),
                ([], {'other': ['Fresh']}, 'the hub already uses fresh for other')):
            with self.subTest(roots=roots, keys=keys):
                self.api.repo_roots = lambda roots=roots: roots
                known.session_keys = lambda keys=keys: keys
                err = self.refused('invalid', 'onboard', *self.request())
                self.assertIn(said, err['error']['message'])

        def broken():
            raise OSError('no list')
        self.api.repo_roots = broken
        known.session_keys = lambda: {}
        err = self.refused('invalid', 'onboard', *self.request())
        self.assertIn('cannot be listed', err['error']['message'])
        # the name known with no folder yet, or at this folder, or as its own session key: read
        self.api.repo_roots = lambda: [('fresh', None), ('Fresh', self.path)]
        known.session_keys = lambda: {'fresh': ['fresh']}
        self.ok(*self.request())

    def test_the_hubs_checkout_and_names_are_checked_again_at_approve(self):
        def elsewhere_checkout():
            self.known = self.elsewhere

        def elsewhere_name():
            self.api.repo_roots = lambda: [('fresh', self.elsewhere)]
        for change, said in ((elsewhere_checkout, 'this machine has'),
                             (elsewhere_name, 'the hub has fresh at')):
            with self.subTest(said=said):
                self.known, self.api.repo_roots = None, lambda: []
                doc_id = self.ok(*self.request())['id']
                change()
                obj = self.decide(doc_id)
                self.assertEqual((obj['status'], obj['applied']), (approvals.APPROVED, False), obj)
                self.assertIn(said, obj['why'])
                self.assertEqual(self.repos(), {'old': self.elsewhere})
                self.assertEqual(self.tip(), self.head)


class WidensTest(unittest.TestCase):
    """onboard.widens: the lines a card shows for a change of the policy file."""
    A, B, C = (os.path.abspath(n) for n in ('kit-a', 'kit-b', 'kit-c'))

    def lines(self, before, after):
        return onboard.widens(json.dumps(before), json.dumps(after))

    def test_an_added_path_names_who_reaches_whom(self):
        self.assertEqual(self.lines({'guard_repo_groups': {'g': [self.A, self.B]}},
                                    {'guard_repo_groups': {'g': [self.A, self.B, self.C]}}),
                         ["guard_repo_groups g: adds %s; it and %s, %s reach each other's linked "
                          "worktrees, and their coordinators each other's main checkouts"
                          % (self.C, self.A, self.B)])

    def test_a_new_group_lists_its_members_and_a_dropped_path_is_named(self):
        self.assertEqual(self.lines({'guard_repo_groups': {'g': [self.A, self.B]}},
                                    {'guard_repo_groups': {'g': [self.A], 'h': [self.B, self.C]}}),
                         ['guard_repo_groups g: drops %s' % self.B,
                          "guard_repo_groups h: a new group of %s, %s; they reach each other's "
                          "linked worktrees, and their coordinators each other's main checkouts"
                          % (self.B, self.C)])

    def test_other_keys_are_named_and_a_side_that_is_no_object_gives_nothing(self):
        self.assertEqual(self.lines({'temp_dir': self.A, 'guard_rules': {}},
                                    {'temp_dir': self.B, 'guard_rules': {}, 'pm_watch': {}}),
                         ['also changes: pm_watch, temp_dir'])
        self.assertEqual(onboard.widens('[]', '{}'), [])
        self.assertEqual(onboard.widens('{}', '{'), [])


class PolicyFileTest(test_api.ApiCase):
    """A change of the PM repository's policy file (onboard.POLICY_PATH), asked for in a
    repository whose linked worktree on kit/w holds the file locate() names (a stand-in
    Location), and applied by the owner's approve there."""

    def setUp(self):
        super().setUp()
        self.home = testhome.temp_home(self)
        self.a, self.b, self.c = (os.path.join(self.home, n) for n in ('a', 'b', 'c'))
        self.repo = TempRepo()
        self.addCleanup(self.repo.cleanup)
        self.repo.git('remote', 'add', 'origin', URL)
        self.before = self.text({'guard_repo_groups': {'pm': [self.a, self.b]}})
        self.repo.write(onboard.POLICY_PATH, self.before)
        self.repo.write('notes.md', 'notes\n')
        self.head = self.repo.commit('policy', onboard.POLICY_PATH, 'notes.md')
        self.repo.worktree('w')
        self.wt, why = applier.worktree_for(self.repo.root, 'kit/w')
        self.assertIsNone(why)
        self.located(self.wt)
        self.api = api.Api(self.store, clock=test_api.CLOCK, session_keys=lambda: {COORD},
                           approval_key=lambda: KEY,
                           checkout=lambda repo: self.repo.root if repo == REPO else None,
                           repo_name=lambda repo: COORD if repo == REPO else None)
        self.api.coordinators = lambda: {}

    def located(self, pm):
        """locate() names the policy file of the PM repository `pm` from now on."""
        folder = os.path.join(pm, kuser.DIR_NAME)
        path = os.path.join(folder, kuser.FILE_NAME)
        loc = kuser.Location(kuser.OK, path, os.path.join(folder, kuser.LOCAL_FILE_NAME), folder,
                             pm, None, None, None, self.home, path)
        patch = mock.patch.object(kuser, 'locate', return_value=loc)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def text(body):
        return json.dumps(body, indent=2) + '\n'

    def request(self, body, more=()):
        files = [{'path': onboard.POLICY_PATH, 'base_blob': approvals.blob_id(self.before),
                  'content': body if isinstance(body, str) else self.text(body)}] + list(more)
        return self.ok('POST', '/approvals', AGENT, {
            'repo': URL, 'title': 'Group c with a and b', 'head': self.head, 'branch': 'kit/w',
            'files': files})['id']

    def decide(self, doc_id):
        return self.ok('POST', '/approvals/%s/decide' % doc_id, OWNER,
                       {'decision': 'approve', 'if_version': 1}, strong=True)

    def tip(self):
        return self.repo.git('rev-parse', 'refs/heads/kit/w')

    def applied(self, doc_id, commit):
        """(valid, why) of GET approvals/{id}/applied."""
        got = self.ok('GET', '/approvals/%s/applied' % doc_id, AGENT, query={'commit': commit})
        return got['valid'], got['why']

    def grouped(self):
        return {'guard_repo_groups': {'pm': [self.a, self.b, self.c]}}

    def refused_unapplied(self, doc_id, said):
        obj = self.decide(doc_id)
        self.assertEqual((obj['status'], obj['applied']), (approvals.APPROVED, False), obj)
        self.assertIn(said, obj['why'])
        self.assertIn(said, self.store.get('approvals', doc_id)['apply']['error'])
        self.assertEqual(self.tip(), self.head)

    def test_the_request_stores_what_it_widens_and_show_prints_it(self):
        doc_id = self.request(self.grouped())
        widens = self.store.get('approvals', doc_id)['widens']
        self.assertEqual(len(widens), 1, widens)
        self.assertTrue(widens[0].startswith('guard_repo_groups pm: adds %s; it and ' % self.c),
                        widens)

    def test_an_approved_change_is_applied_and_reads_as_applied(self):
        doc_id = self.request(self.grouped())
        obj = self.decide(doc_id)
        self.assertEqual((obj['status'], obj['applied']), (approvals.CONSUMED, True), obj)
        self.assertEqual(self.tip(), obj['commit'])
        self.assertEqual(self.applied(doc_id, obj['commit']), (True, ''))
        self.assertFalse(self.applied(doc_id, self.head)[0])

    def test_applied_answers_unknown_for_an_unknown_or_ill_formed_id(self):
        for doc_id in ('A-99', 'nope'):
            self.assertEqual(self.applied(doc_id, 'c' * 40), (False, approvals.WHY_UNKNOWN),
                             doc_id)

    def test_applied_calls_no_git_for_a_commit_that_is_not_40_lowercase_hex(self):
        doc_id = self.request(self.grouped())
        self.decide(doc_id)
        with mock.patch.object(gitcmd, 'call', side_effect=AssertionError('git was called')):
            for commit in ('HEAD', 'C' * 40, '--all', ''):
                valid, why = self.applied(doc_id, commit)
                self.assertFalse(valid, commit)
                self.assertIn('40 lowercase hex', why)

    def test_a_policy_file_that_does_not_load_is_refused_before_any_commit(self):
        doc_id = self.request({'owner_email': 'x@example.invalid'})
        self.refused_unapplied(doc_id, 'the machine config does not load with it: ')

    def test_a_file_that_is_not_this_machines_machine_config_is_refused(self):
        doc_id = self.request(self.grouped())
        self.located(self.home)
        self.refused_unapplied(doc_id, "not this machine's machine config")

    def test_the_at_base_probe_refuses_when_any_approved_path_moved_from_its_base_at_head(self):
        base = approvals.blob_id(self.before)
        notes = {'path': 'notes.md', 'base_blob': approvals.blob_id('notes\n'), 'content': 'n\n'}
        d = {'files': [{'path': onboard.POLICY_PATH, 'base_blob': base,
                        'content': self.text(self.grouped())}, notes]}
        paths = [onboard.POLICY_PATH, 'notes.md']
        self.assertIsNone(apiapprovals._at_base(d, self.wt, paths))
        self.assertIsNone(apiapprovals._at_base(d, self.wt, ['notes.md']))  # no exact-apply path
        # notes.md moves first, then the policy file too: the first moved path is named
        for path, text in (('notes.md', 'moved\n'), (onboard.POLICY_PATH, self.text({}))):
            with self.subTest(path=path):
                self.repo.write(os.path.join('.claude', 'worktrees', 'w', path), text)
                self.repo.git('add', '--', path, cwd=self.wt)
                self.repo.git('commit', '-q', '-m', 'moved', cwd=self.wt)
                self.assertEqual(apiapprovals._at_base(d, self.wt, paths),
                                 'HEAD changed %s since the request: ask again' % path)
                self.assertIsNone(apiapprovals._at_base(d, self.wt, ['notes.md']))

    RULES = kuser.GROUPS_DIR + 'pm/' + kuser.RULES_NAME

    def request_rules(self, content='Shared rules.\n', head=None, base=None):
        """A request for the group rules file alone (default a new file: no base)."""
        return self.ok('POST', '/approvals', AGENT, {
            'repo': URL, 'title': 'Group pm rules', 'head': head or self.head, 'branch': 'kit/w',
            'files': [{'path': self.RULES, 'base_blob': base and approvals.blob_id(base),
                       'content': content}]})['id']

    def commit_rules(self, text):
        """Commit the group rules file as `text` on kit/w; the new tip."""
        self.repo.write(os.path.join('.claude', 'worktrees', 'w', self.RULES), text)
        self.repo.git('add', '--', self.RULES, cwd=self.wt)
        self.repo.git('commit', '-q', '-m', 'rules', cwd=self.wt)
        return self.tip()

    def test_a_group_rules_approval_is_applied_at_its_base_and_reads_as_applied(self):
        # docs/hub-approvals.md "Group rules": no machine config in it, so no "deletes" refusal
        doc_id = self.request_rules()
        obj = self.decide(doc_id)
        self.assertEqual((obj['status'], obj['applied']), (approvals.CONSUMED, True), obj)
        self.assertEqual(self.repo.git('show', '%s:%s' % (obj['commit'], self.RULES)), 'Shared rules.')
        self.assertEqual(self.applied(doc_id, obj['commit']), (True, ''))
        d = {'files': [{'path': self.RULES, 'base_blob': None, 'content': 'x\n'}]}
        self.assertIsNone(apiapprovals._policy_loads(d, self.wt, [self.RULES]))

    def test_a_group_rules_file_moved_at_head_is_refused_by_the_at_base_probe(self):
        # the hub never merges a rules file: its commit must be the exact signed change
        d = {'files': [{'path': self.RULES, 'base_blob': None, 'content': 'Shared rules.\n'}]}
        self.assertIsNone(apiapprovals._at_base(d, self.wt, [self.RULES]))
        self.commit_rules('Someone else.\n')
        self.assertEqual(apiapprovals._at_base(d, self.wt, [self.RULES]),
                         'HEAD changed %s since the request: ask again' % self.RULES)
        d['files'][0]['base_blob'] = approvals.blob_id('Someone else.\n')
        self.assertIsNone(apiapprovals._at_base(d, self.wt, [self.RULES]))

    def test_the_apply_runs_the_at_base_probe_and_its_refusal_commits_nothing(self):
        doc_id = self.request_rules()
        with mock.patch.object(apiapprovals, '_at_base', return_value='held at base') as probe:
            obj = self.decide(doc_id)
        self.assertEqual((obj['status'], obj['applied']), (approvals.APPROVED, False), obj)
        self.assertIn('held at base', obj['why'])
        self.assertEqual(self.tip(), self.head)
        self.assertEqual(probe.call_args.args[2], [self.RULES])

    def test_the_probe_refuses_an_approval_that_deletes_the_policy_file(self):
        d = {'files': [{'path': onboard.POLICY_PATH, 'base_blob': approvals.blob_id(self.before),
                        'content': None}]}
        self.assertEqual(apiapprovals._policy_loads(d, self.wt, [onboard.POLICY_PATH]),
                         'the approval deletes the machine config: it is changed, never removed')


class SupersedeVerbTest(test_hub_cli.VerbCase):
    def setUp(self):
        super().setUp()
        # a minute back: the server's clock is read to the second
        now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=1)
        self.assertEqual(self.hub.store.add('approvals', doc(now)).id, 'A-001')
        self.assertEqual(self.hub.store.add('approvals', doc(now)).id, 'A-002')
        self.hub.api.repo_name = {REPO: COORD}.get       # URL's repository is configured
        self.hub.api.coordinators = dict

    def test_show_prints_what_a_policy_file_change_widens(self):
        self.hub.store.update('approvals', 'A-001', {'widens': ['guard_repo_groups pm: drops X']})
        self.assertIn('widens guard_repo_groups pm: drops X', self.ok('approvals', 'show', 'A-001'))

    def test_supersede_prints_superseded_and_show_gives_the_note(self):
        err = self.refused('approvals', 'supersede', 'A-001', '--by', 'A-002', '--from', 'x',
                           '--if-version', '1')
        self.assertTrue(err.startswith('REFUSED forbidden: '), err)
        self.assertEqual(self.ok('approvals', 'supersede', 'A-001', '--by', 'A-002', '--from', COORD,
                                 '--if-version', '1'), ['SUPERSEDED A-001 by A-002'])
        shown = self.ok('approvals', 'show', 'A-001')
        self.assertTrue(shown[0].startswith('A-001 superseded [github.com/o/r] '), shown)
        note = [line for line in shown if line.startswith('superseded by ')]
        self.assertEqual(len(note), 1, shown)
        self.assertTrue(note[0].startswith('superseded by A-002 from r at '), note)
        self.assertEqual([line.split()[0] for line in self.ok('approvals', '--status', 'superseded')],
                         ['A-001'])


if __name__ == '__main__':
    unittest.main()
