"""Design pulls (docs/backlog.md "Design pulls"): `pull --design` writes `design:`, the code main
the design reads, and claims no scope or resource (offer.claims), so it collides with nothing and
nothing collides with it. Its branch's plain re-pull claims the scope (plan_claim.claim_design)
with the checks a pull runs, moves `design:` to `design_base:`, and prints the STALE note when
main changed the scope since: a note, never a refusal. offer.section_span, the one reading of a
level-2 section's extent. End to end through Store.write on a no-remote ref store."""
import unittest

from kitlib.backlog import check as checkmod
from kitlib.backlog import offer as omod
from kitlib.backlog import plan as pmod
from kitlib.backlog import policy
from kitlib.backlog.errors import Refusal, Usage

from tests.backlog.helpers import BRANCH, TODAY, StoreCase, messages, priced

HOLDER = 'kit/holder'


def held(rid='HOLD', scope='kitlib/backlog/**', **over):
    return priced(rid, state='pulled', pulled_at=TODAY, pulled_by=HOLDER, scope=scope, **over)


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

    def test_the_schema_reads_the_keys(self):
        sha = 'a' * 40
        self.assertEqual(messages(state='pulled', pulled_at=TODAY, pulled_by=BRANCH, design=sha,
                                  design_base='b' * 64), [])
        self.assertIn('`design` is set, and this is not an item with `state: pulled`',
                      messages(design=sha))
        self.assertIn('`design_base`: `xyz` is not a commit id - 40 or 64 lower-case hex',
                      messages(design_base='xyz'))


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
