"""Design pulls (docs/backlog.md "Design pulls"): `pull --design` writes `design:`, the code main
the design reads, and claims no scope or resource (offer.claims), so it collides with nothing and
nothing collides with it. Its branch's plain re-pull claims the scope (plan_claim.claim_design)
with the checks a pull runs, moves `design:` to `design_base:`, and prints the STALE note when
main changed the scope since: a note, never a refusal; the scope it claims is the record's
`## Files` when that lists any path. `design-approve` (plan_claim.plan_approve) writes a design
review's approval (`design_by`, and `design_sha` it hashes from the record's own `## Design`) and
claims a design pull with it, and refuses the same reviewer onto a design changed since it
approved (the cheap close); design_text is the form it hashes. offer.section_span, the one reading of a level-2 section's extent. End to end
through Store.write on a no-remote ref store; the guard's read of a branch's design pulls and
approvals (opener.branch_designs) on a real two-store layout."""
import json
import os
import unittest
from unittest import mock

from kitlib.backlog import check as checkmod
from kitlib.backlog import offer as omod
from kitlib.backlog import opener
from kitlib.backlog import plan as pmod
from kitlib.backlog import plan_claim
from kitlib.backlog import policy
from kitlib.backlog.errors import Failure, Refusal, Usage
from kitlib.config import pmdata

from tests.backlog.helpers import BRANCH, TODAY, StoreCase, live_store, messages, priced
from tests.backlog.test_unblock_restores_pull import NEWCOMER, OTHER, RestoreCase

HOLDER = 'kit/holder'
GONE = 'kit/gone-branch'
EARLIER = '2026-10-01'


# A design file's text: its headings `###` or deeper, so the record's `## Design` holds it whole.
DESIGN = '### The design\nIt changes `pkg/a.py`.\n### Detail\nA deeper heading is part of it.'


def held(rid='HOLD', scope='kitlib/backlog/**', **over):
    return priced(rid, state='pulled', pulled_at=TODAY, pulled_by=HOLDER, scope=scope, **over)


def body(design=DESIGN, files=('pkg/a.py',)):
    """A record body with `## Design` (None: none) and `## Files` (None: none)."""
    out = ['Why it is needed.']
    if design is not None:
        out += ['', '## Design', '', design, '']
    if files is not None:
        out += ['## Files', ''] + ['- `%s`' % f for f in files]
    return '\n'.join(out)


class DesignPull(StoreCase):
    remote = False

    def setUp(self):
        super().setUp()
        self.repo.git('branch', HOLDER)
        self.ctx = pmod.Context(self.store, self.repo.root, branch=BRANCH, today=TODAY,
                                resources={'dev-clone': 1})

    def head(self):
        return self.repo.git('rev-parse', 'HEAD').strip()

    def took(self, change, rows):
        self.assertEqual(getattr(change, 'rows', None) or None, rows)
        self.assertEqual(change.subject.endswith(policy.COLLISION_MARK), bool(rows))

    def test_a_design_pull_of_a_record_a_live_pull_collides_with_claims_nothing(self):
        self.seed(held(), priced('FOO', scope='kitlib/backlog/scope.py'))
        change = self.verb('pull', 'FOO', design=True)
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('pulled_by'), r.get('design'), r.get('preempt')),
                         ('pulled', BRANCH, self.head(), None))
        self.assertEqual(change.subject, 'backlog: pull FOO onto %s for its design' % BRANCH)
        self.took(change, None)

    def test_a_design_pull_out_of_order_for_another_reason_still_needs_a_reason(self):
        self.seed(priced('TOP', priority='1', scope='docs/**'),
                  priced('FOO', priority='5', scope='docs/x.md'))
        with self.assertRaises(Refusal) as cm:
            self.verb('pull', 'FOO', design=True)
        self.assertIn('not in `next`\'s offer', str(cm.exception))

    def test_a_design_pull_holds_no_scope_or_resource(self):
        self.seed(held('DES', uses='dev-clone', design=self.head()),
                  priced('FOO', scope='kitlib/backlog/scope.py', uses='dev-clone'))
        snap = self.store.load()
        self.assertEqual(omod.claims(snap.readable), [snap.get('FOO')])
        self.assertEqual(omod.resource_load([snap.get('DES')], {'dev-clone': 1}),
                         {'dev-clone': []})
        change = self.verb('pull', 'FOO')
        self.assertEqual((self.get('FOO').get('state'), self.get('FOO').get('preempt')),
                         ('pulled', None))
        self.took(change, None)
        result = checkmod.check_pull_records(self.store.load())
        self.assertEqual((result.findings, result.warnings), ([], []))

    def test_the_branchs_plain_re_pull_claims_the_scope(self):
        self.seed(priced('FOO', scope='pkg/**'))
        self.verb('pull', 'FOO', design=True)
        base = self.get('FOO').get('design')
        change = self.verb('pull', 'FOO')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('design'), r.get('design_base')),
                         ('pulled', None, base))
        self.assertEqual(change.subject, 'backlog: pull FOO onto %s, claiming its scope' % BRANCH)
        self.assertTrue(any(l.startswith('CLAIMED FOO') for l in change.lines), change.lines)
        self.assertFalse([l for l in change.lines if l.startswith('STALE')])
        self.took(change, None)

    def test_the_claim_refuses_on_a_live_collision_and_a_lead_takes_the_row(self):
        self.seed(held(), priced('FOO', scope='kitlib/backlog/scope.py'))
        self.verb('pull', 'FOO', design=True)
        for kw in ({}, {'may_collide': True}, {'reason': 'needed now'}):
            with self.subTest(**kw):
                with self.assertRaises(Refusal) as cm:
                    self.verb('pull', 'FOO', **kw)
                self.assertIn('`pull-collision`', str(cm.exception))
                self.assertIn('HOLD (in flight on %s)' % HOLDER, str(cm.exception))
                self.assertIsNotNone(self.get('FOO').get('design'))
        change = self.verb('pull', 'FOO', reason='needed now', may_collide=True)
        r = self.get('FOO')
        self.assertEqual((r.get('design'), r.get('preempt')), (None, 'needed now'))
        self.took(change, ['pull-collision'])

    def test_stale_is_a_note_at_the_claim_and_at_a_later_pull(self):
        self.seed(priced('FOO', scope='pkg/**'))
        self.verb('pull', 'FOO', design=True)
        base = self.get('FOO').get('design')
        self.repo.write('pkg/a.py', 'x = 1\n')
        self.repo.write('other/b.py', 'y = 1\n')
        self.repo.commit('main moves', 'pkg/a.py', 'other/b.py')
        want = ('STALE: main changed pkg/a.py in the design\'s scope since %s; ask a design '
                'reviewer to re-check ## Design' % base[:10])
        change = self.verb('pull', 'FOO')
        self.assertIn(want, change.lines)
        self.assertEqual(self.get('FOO').get('design_base'), base)
        self.verb('release', 'FOO', 'back to the queue')
        self.assertEqual(self.get('FOO').get('design_base'), base)
        self.assertIn(want, self.verb('pull', 'FOO').lines)

    def test_stale_is_a_note_when_git_cannot_tell(self):
        """A code main that does not resolve (`_code_main` gives no sha, or fails) or a base git
        does not hold: a NOTE, never a refusal and never a crash."""
        note = 'NOTE: cannot tell whether main changed the design\'s scope since aaaaaaaaaa: %s'
        for kw, why in (({'return_value': ('main', '')}, 'the code main does not resolve'),
                        ({'side_effect': Failure('no main here')}, 'no main here')):
            with self.subTest(why=why), mock.patch.object(plan_claim.narrow, '_code_main', **kw):
                self.assertEqual(plan_claim.stale_lines(self.ctx, 'a' * 40, ['pkg/**']),
                                 [note % why])
        self.seed(priced('FOO', scope='pkg/**', design_base='0' * 40))
        change = self.verb('pull', 'FOO')
        notes = [l for l in change.lines if l.startswith('NOTE: cannot tell whether main')]
        self.assertEqual(len(notes), 1, change.lines)
        self.assertEqual(self.get('FOO').get('state'), 'pulled')

    def dead(self, rid, **over):
        """A dead pull of this session (no branch by its `pulled_by`): one a takeover takes."""
        self.store.session = 'kit'
        return priced(rid, state='pulled', pulled_at=EARLIER, pulled_by=GONE, session='kit',
                      **over)

    def test_a_takeover_of_a_dead_design_pull_runs_no_collision_check(self):
        self.seed(held(), self.dead('DES', scope='kitlib/backlog/scope.py', design=self.head()))
        change = self.verb('pull', 'DES')
        r = self.get('DES')
        self.assertEqual((r.get('pulled_by'), r.get('design')), (BRANCH, self.head()))
        self.assertFalse([l for l in change.lines if 'collides' in l], change.lines)
        self.took(change, None)
        with self.assertRaises(Refusal) as cm:        # the claim runs the checks it skipped
            self.verb('pull', 'DES')
        self.assertIn('`pull-collision`', str(cm.exception))

    def test_a_takeover_of_a_dead_pull_with_design_base_prints_stale(self):
        base = self.head()
        self.repo.write('pkg/a.py', 'x = 1\n')
        self.repo.commit('main moves', 'pkg/a.py')
        self.seed(self.dead('DEAD', scope='pkg/**', design_base=base))
        change = self.verb('pull', 'DEAD')
        self.assertIn('took over a dead pull from %s' % GONE, '\n'.join(change.lines))
        self.assertIn('STALE: main changed pkg/a.py in the design\'s scope since %s; ask a '
                      'design reviewer to re-check ## Design' % base[:10], change.lines)

    def test_a_takeover_drops_the_dead_pulls_approval(self):
        sha = plan_claim.design_sha(DESIGN)
        self.seed(self.dead('DEAD', scope='pkg/**', body=body(), design_by='a1b2', design_sha=sha))
        change = self.verb('pull', 'DEAD')
        r = self.get('DEAD')
        self.assertEqual((r.get('pulled_by'), r.get('design_by'), r.get('design_sha')), (BRANCH, None, None))
        self.assertIn('  design_by:  a1b2 dropped (publish a design review on this branch)', change.lines)

    def test_the_claim_narrows_the_scope_to_files(self):
        """A plain re-pull and a `--reason` one both claim `## Files`, never the whole scope; a
        `## Files` that lists nothing leaves the scope whole."""
        for kw in ({}, {'reason': 'needed now', 'may_collide': True}):
            with self.subTest(**kw):
                self.seed(priced('FOO', scope=['pkg/**', 'docs/**'], body=body(files=('pkg/a.py', 'docs/a.md'))))
                self.verb('pull', 'FOO', design=True)
                change = self.verb('pull', 'FOO', **kw)
                self.assertEqual(self.get('FOO').all('scope'), ['pkg/a.py', 'docs/a.md'])
                self.assertIn('  scope:      pkg/a.py / docs/a.md (its `## Files`)', change.lines)
        self.seed(priced('BAR', scope='pkg/**', body=body(files=())))
        self.verb('pull', 'BAR', design=True)
        self.verb('pull', 'BAR')
        self.assertEqual(self.get('BAR').all('scope'), ['pkg/**'])

    def test_the_claim_of_files_misses_a_live_pull_the_whole_scope_meets(self):
        """A live pull holds pkg/b.py: claiming `## Files` pkg/a.py under the scope pkg/** collides with
        nothing, by a plain re-pull or by the approval."""
        for claim in (lambda: self.verb('pull', 'FOO'), lambda: self.approve()):
            with self.subTest(claim=claim):
                self.seed(held(scope='pkg/b.py'), priced('FOO', scope='pkg/**', body=body()))
                self.verb('pull', 'FOO', design=True)
                self.took(claim(), None)
                r = self.get('FOO')
                self.assertEqual((r.get('design'), r.get('preempt'), r.all('scope')), (None, None, ['pkg/a.py']))

    def test_the_claim_refuses_files_it_cannot_read_or_outside_the_scope(self):
        for files, said in ((['other/b.py'], '`set FOO --add-scope <path>`'),
                            (None, 'its `## Files` cannot be read')):
            with self.subTest(files=files):
                text = body(files=files or ('pkg/a.py',))
                if files is None:
                    text += '\n### sub'
                self.seed(priced('FOO', scope='pkg/**', body=text))
                if not self.get('FOO').get('design'):
                    self.verb('pull', 'FOO', design=True)
                with self.assertRaises(Refusal) as cm:
                    self.verb('pull', 'FOO')
                self.assertIn(said, str(cm.exception))
                self.assertIsNotNone(self.get('FOO').get('design'))

    def approve(self, rid='FOO', reviewer='a1b2', branch=BRANCH):
        ctx = pmod.Context(self.store, self.repo.root, branch=branch, today=TODAY,
                           resources={'dev-clone': 1})
        change, _tip = self.store.write(lambda s: plan_claim.plan_approve(s, ctx, rid, reviewer))
        return change

    def test_approve_writes_the_sections_own_sha(self):
        """plan_approve hashes the record's `## Design` itself: no caller hands it a sha."""
        other = '### Another design\nIt changes `pkg/a.py` too.'
        self.seed(priced('FOO', state='pulled', pulled_at=TODAY, pulled_by=BRANCH, scope='pkg/**',
                         body=body(other)))
        self.approve()
        self.assertEqual(self.get('FOO').get('design_sha'), plan_claim.design_sha(other))
        self.assertNotEqual(plan_claim.design_sha(other), plan_claim.design_sha(DESIGN))

    def test_the_cheap_close_refuses_the_same_review_onto_a_changed_design(self):
        """A republish by the reviewer already on the record, onto a `## Design` changed since it
        approved, is refused and writes nothing; another reviewer, or the same text, is not."""
        self.seed(priced('FOO', state='pulled', pulled_at=TODAY, pulled_by=BRANCH, scope='pkg/**',
                         body=body()))
        self.approve()
        self.approve()                                  # the same text again: no change, no refusal
        self.verb('set', 'FOO', [], body=body(DESIGN + '\nAn edit after the review.'))
        with self.assertRaises(Refusal) as cm:
            self.approve()
        self.assertIn('the `## Design` of `FOO` changed since a1b2 approved it: a changed design needs a fresh '
                      'review', str(cm.exception))
        self.assertEqual(self.get('FOO').get('design_sha'), plan_claim.design_sha(DESIGN))
        self.approve(reviewer='c3d4')
        r = self.get('FOO')
        self.assertEqual((r.get('design_by'), r.get('design_sha')),
                         ('c3d4', plan_claim.design_sha(DESIGN + '\nAn edit after the review.')))

    def test_approve_claims_a_design_pull(self):
        self.seed(priced('FOO', scope='pkg/**', body=body()))
        self.verb('pull', 'FOO', design=True)
        base = self.get('FOO').get('design')
        change = self.approve()
        r = self.get('FOO')
        self.assertEqual((r.get('design'), r.get('design_base'), r.get('design_by'), r.get('design_sha'),
                          r.all('scope')),
                         (None, base, 'a1b2', plan_claim.design_sha(DESIGN), ['pkg/a.py']))
        self.assertEqual(change.subject, 'backlog: approve design of FOO on %s, claiming its scope' % BRANCH)
        self.took(change, None)

    def test_approve_on_a_claimed_pull_writes_only_the_keys(self):
        self.seed(priced('FOO', state='pulled', pulled_at=TODAY, pulled_by=BRANCH, scope='pkg/**',
                         body=body()))
        change = self.approve()
        r = self.get('FOO')
        self.assertEqual((r.get('design_by'), r.get('design_sha'), r.all('scope')),
                         ('a1b2', plan_claim.design_sha(DESIGN), ['pkg/**']))
        self.assertEqual(change.subject, 'backlog: approve design of FOO on %s' % BRANCH)

    def test_approve_refuses_what_it_cannot_approve(self):
        self.seed(priced('NONE', state='pulled', pulled_at=TODAY, pulled_by=BRANCH, scope='pkg/**',
                         body=body(design=None)),
                  priced('FOO', state='pulled', pulled_at=TODAY, pulled_by=BRANCH, scope='pkg/**',
                         body=body()),
                  held('THEIRS', scope='pkg/**', body=body()))
        for rid, said in (
                ('NONE', '`NONE` has no `## Design` text'),
                ('THEIRS', '`THEIRS` is not pulled by %s' % BRANCH)):
            with self.subTest(rid=rid):
                with self.assertRaises(Refusal) as cm:
                    self.approve(rid)
                self.assertIn(said, str(cm.exception))
                self.assertIsNone(self.get(rid).get('design_by'))

    def test_approve_refuses_files_outside_the_scope_or_unreadable(self):
        for rid, files, extra, said in (('OUT', ('other/b.py',), '', '`set OUT --add-scope <path>`'),
                                        ('BAD', ('pkg/a.py',), '\n```\n## X\n```', 'cannot be read')):
            with self.subTest(rid=rid):
                self.seed(priced(rid, scope='pkg/**', body=body(files=files) + extra))
                self.verb('pull', rid, design=True)
                with self.assertRaises(Refusal) as cm:
                    self.approve(rid)
                self.assertIn(said, str(cm.exception))
                r = self.get(rid)
                self.assertEqual((r.get('design_by'), r.get('design') is not None), (None, True))

    def test_approve_over_a_live_collision_refuses_and_writes_nothing(self):
        self.seed(held(scope='pkg/a.py'), priced('FOO', scope='pkg/**', body=body()))
        self.verb('pull', 'FOO', design=True)
        with self.assertRaises(Refusal) as cm:
            self.approve()
        self.assertIn('`pull-collision`', str(cm.exception))
        r = self.get('FOO')
        self.assertEqual((r.get('design_by'), r.get('design') is not None), (None, True))

    def test_design_text_is_the_plain_lf_form(self):
        plain = '# T\nline one\n\n  indented'
        for text in ('\ufeff' + plain.replace('\n', '\r\n'), '\n\n' + plain + '  \n\n\n',
                     plain.replace('one', 'one \t'), '\r\n' + plain + '\r\n'):
            with self.subTest(text=text):
                self.assertEqual(plan_claim.design_text(text), plain)
                self.assertEqual(plan_claim.design_sha(text), plan_claim.design_sha(plain))
        self.assertNotEqual(plan_claim.design_sha(plain + 'x'), plan_claim.design_sha(plain))

    def test_release_drops_the_approval(self):
        self.seed(priced('FOO', scope='pkg/**', body=body()))
        self.verb('pull', 'FOO', design=True)
        self.approve()
        self.verb('release', 'FOO', 'not needed this week')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('design_by'), r.get('design_sha')), ('open', None, None))

    def test_release_drops_design(self):
        self.seed(priced('FOO', scope='pkg/**'))
        self.verb('pull', 'FOO', design=True)
        self.verb('release', 'FOO', 'not needed this week')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('design'), r.get('design_base')),
                         ('open', None, None))

    def test_a_design_pull_of_a_pulled_record_is_usage(self):
        self.seed(held())
        with self.assertRaises(Usage):
            self.verb('pull', 'HOLD', design=True)

    def test_set_refuses_the_design_keys(self):
        self.seed(held('FOO', design=self.head()))
        for changes, unset in (([('design', [self.head()])], []),
                               ([('design_base', [self.head()])], []),
                               ([], ['design']), ([], ['design_base'])):
            with self.subTest(changes=changes, unset=unset):
                with self.assertRaises(Refusal) as cm:
                    self.verb('set', 'FOO', changes, unset)
                self.assertIn('is written only by `pull', str(cm.exception))
        for key in ('design_by', 'design_sha'):
            for changes, unset in (([(key, ['a' * 64])], []), ([], [key])):
                with self.subTest(changes=changes, unset=unset):
                    with self.assertRaises(Refusal) as cm:
                        self.verb('set', 'FOO', changes, unset)
                    self.assertIn('`%s` is written only by the publish of an approving design review' % key,
                                  str(cm.exception))

    def test_the_schema_reads_the_keys(self):
        sha = 'a' * 40
        self.assertEqual(messages(state='pulled', pulled_at=TODAY, pulled_by=BRANCH, design=sha,
                                  design_base='b' * 64), [])
        self.assertIn('`design` is set, and this is not an item with `state: pulled`',
                      messages(design=sha))
        self.assertIn('`design_base`: `xyz` is not a commit id - 40 or 64 lower-case hex',
                      messages(design_base='xyz'))
        self.assertEqual(messages(state='pulled', pulled_at=TODAY, pulled_by=BRANCH, design_by='a1',
                                  design_sha='c' * 64), [])
        for key, value in (('design_by', 'a1'), ('design_sha', 'c' * 64)):
            self.assertIn('`%s` is set, and this is not an item with `state: pulled`' % key,
                          messages(**{key: value}))


class BlockedDesignPull(RestoreCase):
    """A design pull a `block` stopped comes back from the unblock as a design pull (plan_claim
    restore_pull reads the STOPPED_DESIGN line plan_block writes): it claims nothing, so a live
    build pull its scope meets is no warning."""

    def test_an_unblocked_design_pull_comes_back_as_one_and_claims_nothing(self):
        design = self.tip('main')
        self.pulled(scope='area/shared/**', design=design)
        self.advance(NEWCOMER)
        self.seed(priced('BAR', state='pulled', pulled_at=TODAY, pulled_by=NEWCOMER,
                         scope='area/shared/x.py'))
        self.block()
        self.assertIsNone(self.get('FOO').get('design'))
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assertEqual(self.get('FOO').get('design'), design)
        self.assert_nothing_named(change)
        snap = self.store.load()
        holding, _dead, _why = omod.in_flight_split(snap, self.repo.root, 'origin')
        self.assertEqual([r.id for r in omod.claims(holding)], ['BAR'])
        self.assertEqual(checkmod.check_pull_records(snap).findings, [])


class DesignPullsRead(unittest.TestCase):
    """opener.branch_designs, the guard's read: the live store as the PM data worktree names it,
    from a linked worktree's root (store_live.live_store_root), no fetch; an approval is current
    while the record's `## Design` hashes as approved."""
    STORE, BRANCH = 'kit/backlog', 'kit/x'

    def setUp(self):
        main = 'c' * 40                         # a design pull's code main: read, never resolved here
        mine = {'state': 'pulled', 'pulled_at': TODAY, 'pulled_by': self.BRANCH}
        approved = dict(mine, design_by='a1', design_sha=plan_claim.design_sha(DESIGN))
        records = {}
        for rid, fields, text in (('DES', dict(mine, design=main), ''),
                                  ('OTHER', dict(mine, pulled_by='kit/other', design=main), ''),
                                  ('BUILD', dict(mine, design_base=main), ''),
                                  ('APP', approved, body()),
                                  ('DEEP', approved, body(DESIGN + '\n### more')),
                                  ('AFTER', approved, body() + '\n## Notes\nlater'),
                                  ('OPEN', {}, '')):
            records.update(priced(rid, body=text, **fields))
        self.repo, _pm, self.wt = live_store(self, records, self.BRANCH, self.STORE)

    def test_every_pulled_record_of_the_branch_is_read(self):
        """BUILD, a pulled record with neither a design pull nor an approval, is read too: the guard
        tells "no record" from "a record with no approval" (opener.record_approval)."""
        mine = [('AFTER', False, 'a1', True), ('APP', False, 'a1', True), ('BUILD', False, None, False),
                ('DEEP', False, 'a1', False), ('DES', True, None, False)]
        self.assertEqual(opener.branch_designs(self.wt, self.BRANCH), (mine, None))
        self.assertEqual(opener.branch_designs(self.wt, 'kit/other'), ([('OTHER', True, None, False)], None))
        self.assertEqual(opener.branch_designs(self.wt, 'kit/none'), ([], None))
        self.assertEqual(opener.branch_designs(self.repo.root, self.BRANCH), (mine, None))

    def conflicted(self, kit):
        """The worktree's own `.kit.json`, `kit` naming `"tool_tests": "tools/tool_tests.json"`, a
        file a merge left conflict markers in (not JSON): the store's read never opens it."""
        for rel, text in (('.kit.json', json.dumps(dict(kit, tool_tests='tools/tool_tests.json'))),
                          ('tools/tool_tests.json', '{\n<<<<<<< HEAD\n  "untested": []\n=======\n'
                                                    '  "untested": ["x"]\n>>>>>>> theirs\n}\n')):
            full = os.path.join(self.wt, *rel.split('/'))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, 'w', encoding='utf-8') as f:
                f.write(text)

    def test_a_conflicted_tool_tests_file_stops_no_read_of_a_store_the_worktree_names(self):
        """Retribution's layout: the worktree's `.kit.json` names its own store, so the read loads
        that file twice (store_live.live_store_root, then store_open._open_repo), each with only
        store_live.STORE_SECTIONS."""
        self.conflicted({'backlog': {'store': 'main'}})
        approved = priced('APP', body=body(), state='pulled', pulled_at=TODAY, pulled_by=self.BRANCH,
                          design_by='a1', design_sha=plan_claim.design_sha(DESIGN))
        os.makedirs(os.path.join(self.wt, 'docs', 'backlog'))
        with open(os.path.join(self.wt, 'docs', 'backlog', 'APP.md'), 'w', encoding='utf-8') as f:
            f.write(approved['APP'])
        self.assertEqual(opener.branch_designs(self.wt, self.BRANCH), ([('APP', False, 'a1', True)], None))

    def test_a_conflicted_tool_tests_file_stops_no_read_of_the_pm_data_store(self):
        before = opener.branch_designs(self.wt, self.BRANCH)
        self.conflicted({})
        self.assertIsNone(before[1])
        self.assertEqual(opener.branch_designs(self.wt, self.BRANCH), before)

    def test_a_store_that_cannot_be_read_gives_why(self):
        with mock.patch.object(pmdata, 'read', side_effect=pmdata.PmDataError('bad json')):
            got, why = opener.branch_designs(self.wt, self.BRANCH)
        self.assertIsNone(got)
        self.assertIn('bad json', why)


class SectionSpan(unittest.TestCase):
    BODY = ('# Title\n'
            '## Files\n'
            '- `a.py`\n'
            '### a deeper heading stays inside\n'
            '```\n'
            '## a heading in a fence is no heading\n'
            '```\n'
            '## Next\n'
            'text\n')

    def test_the_span_ends_at_the_next_level_one_or_two_heading_outside_a_fence(self):
        self.assertEqual(omod.section_span(self.BODY, 'files'), (1, 7))
        self.assertEqual(omod.section_span(self.BODY, 'next'), (7, 10))
        self.assertEqual(omod.section_span('## FILES  \n- x\n# Top\n', 'files'), (0, 2))
        self.assertIsNone(omod.section_span(self.BODY, 'design'))
        self.assertIsNone(omod.section_span('```\n## Files\n```\n', 'files'))

    def test_files_section_still_refuses_a_fence_or_a_subheading_in_the_span(self):
        self.assertEqual(omod.files_section(self.BODY.replace('```\n', '')
                                            .replace('### a deeper heading stays inside\n', '')
                                            .replace('## a heading in a fence is no heading\n',
                                                     '')), (['a.py'], None))
        fence = '## Files\n- `a.py`\n```\n## X\n```\n- `b.py`\n'
        self.assertEqual(omod.files_section(fence),
                         (None, '`## Files` holds a code fence (`````)'))
        self.assertEqual(omod.files_section('## Files\n- `a.py`\n### sub\n'),
                         (None, '`## Files` holds a subheading (`### sub`)'))


if __name__ == '__main__':
    unittest.main()
