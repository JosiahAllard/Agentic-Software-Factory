"""KIT-BLOCKS-AUTO-CLEAR: an `owner` block names the owner event that ends it (plan_hold.plan_block,
plan.hold_end_error); `next` prints one REVIEW line per record to review
(offer.Banner.review_lines) and, under `--session`, a NOTE naming the pullable records that key
never offers (offer.Banner.session_note); a lead may end an `owner` hold on the owner's own
to-do, question or approval and on nothing else (policy.lead_until). docs/backlog.md "Commands", "next: a short offer's
causes", "Records"."""
import unittest

from kitlib.backlog import policy
from kitlib.backlog import record as rmod
from kitlib.backlog import store as smod
from kitlib.backlog import store_ref
from kitlib.backlog.errors import Refusal, Usage

from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.backlog import test_cli, test_policy
from tests.backlog.helpers import StoreCase, priced, rec, record_text


class OwnerHoldNamesItsEnd(StoreCase):
    remote = False

    def refused(self, rid, says, **kw):
        tip = self.remote_tip()
        with self.assertRaises(Usage) as ctx:
            self.verb('block', rid, ['owner'], **kw)
        self.assertIn(says, str(ctx.exception))
        self.assertIn('questions add --record <REPO>:%s' % rid, str(ctx.exception))
        self.assertEqual(self.remote_tip(), tip)        # nothing written

    def test_an_owner_hold_with_no_end_is_refused_whatever_it_cites(self):
        # A cite is no end: a game repo's `item:<itself>` ask, and asks that did cite a hub id,
        # sat held with nothing to end them
        self.seed(rec('FOO'))
        for kw in (dict(owner_ask='item:FOO until the owner approves the grant lines'),
                   dict(owner_ask='Q-123: which one?'),
                   dict(owner_ask='which one?', reason='asked as A-120 on the hub')):
            self.refused('FOO', '`FOO --on owner` needs `--until` with its end', **kw)

    def test_an_owner_event_is_its_end(self):
        self.seed(rec('FOO'))
        self.verb('block', 'FOO', ['owner'], owner_ask='Q-131: which one?',
                  until='question:Q-131 answered')
        r = self.get('FOO')
        self.assertEqual((r.all('blocked_on'), r.all('until'), r.all('owner_ask')),
                         (['owner'], ['owner question:Q-131 answered'], ['Q-131: which one?']))

    def test_a_reblock_of_a_hold_with_no_end_says_so(self):
        self.seed(rec('FOO', state='blocked', blocked_on='owner', owner_ask='item:FOO first'))
        self.refused('FOO', '(the hold it has names no end the kit checks)',
                     reason='waits on Q-130 now')

    def test_the_hubs_park_passes_over_an_old_stored_self_cite(self):
        # recordwrite.park: owner_ask None (the record keeps one), its PARK_REASON cites the id
        self.seed(rec('FOO', state='blocked', blocked_on='live-client', owner_ask='item:FOO'))
        self.verb('block', 'FOO', ['owner'], reason='asked as Q-140 on the Action Hub by kit',
                  until='question:Q-140 answered', role_checked=True)
        self.assertEqual((self.get('FOO').all('blocked_on'), self.get('FOO').all('until')),
                         (['live-client', 'owner'], ['owner question:Q-140 answered']))

    def test_a_set_adds_no_owner_hold(self):
        # `set` writes no `until`, so it may not add a hold with one to name
        self.seed(rec('FOO'), rec('BAR'))
        for rid, ask in (('FOO', 'Q-150: which one?'), ('BAR', None)):
            tip = self.remote_tip()
            changes = [('state', ['blocked']), ('blocked_on', ['owner'])]
            changes += [('owner_ask', [ask])] if ask else []
            with self.assertRaises(Usage) as ctx:
                self.verb('set', rid, changes, role_checked=True)
            self.assertIn('`set %s --blocked-on owner` writes no `until`' % rid,
                          str(ctx.exception))
            self.assertIn('Instead: `block %s --on owner --until' % rid, str(ctx.exception))
            self.assertEqual(self.remote_tip(), tip)


class NextLines(unittest.TestCase):
    """Through tools/backlog.py `next`."""
    setUp = test_cli.Cli.setUp
    run_tool = test_cli.Cli.run_tool
    ok = test_cli.Cli.ok

    def publish(self, texts):
        backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
        backend.publish(smod.Store(backend, rmod.Rules()).load(), texts, 'seed\n')

    def test_each_record_to_review_gets_a_line_and_keeps_its_mark(self):
        # A game repo's drain-inventory record: `review: owner-answer` sat 57 h behind a bare count
        self.publish({
            'AAA': record_text(id='AAA', priority='2', priority_by='agent', scope='a/aaa.py',
                               review='owner-answer 2026-11-01',
                               answer=['Q-1600 2026-10-20T09:00:00-05:00',
                                       'Q-1673 2026-11-01T10:00:00-05:00']),
            'BBB': record_text(id='BBB', priority='-', scope='a/bbb.py',
                               review='hub 2026-11-02'),
            'CCC': record_text(id='CCC', priority='3', priority_by='agent', scope='a/ccc.py')})
        out = self.ok('next')
        self.assertIn('2 to review', out)
        self.assertIn("REVIEW AAA: owner answer Q-1673 filed 2026-11-01 -> read '## Owner "
                      "answer', then clear-review AAA --reason \"<what you read>\"", out)
        self.assertIn('REVIEW BBB: marked by hub 2026-11-02 -> read the record, then '
                      'clear-review BBB --reason "<what you read>"', out)
        self.assertEqual(out.count('REVIEW '), 2, out)
        self.assertIn('review:', self.ok('show', 'AAA'))         # `next` clears nothing

    def test_a_session_short_offer_names_what_other_keys_hold(self):
        # A game repo: `next --session <key>` offered 0 while plain `next` offered 8
        texts = {}
        for rid, session in (('AAA', None), ('BBB', None), ('CCC', 'retri'), ('DDD', 'kit')):
            over = {'session': session} if session else {}
            texts[rid] = record_text(id=rid, priority='2', priority_by='agent',
                                     scope='a/%s.py' % rid.lower(), **over)
        self.publish(texts)
        out = self.ok('--session', 'kit', 'next')
        self.assertIn('NEXT (1 offered, session kit)', out)
        self.assertIn('NOTE: 3 pullable carry other sessions (retri: 1) or none (2); this key '
                      'offers 1; the 2 untagged are in plain `next` (no --session)', out)
        self.assertNotIn('NOTE: 3 pullable', self.ok('next'))      # no key, no note
        out = self.ok('--session', 'kit', 'next', '--cap', '1')
        self.assertNotIn('pullable carry other sessions', out)   # a full offer is not short
        self.publish({'AAA': None, 'BBB': None})
        out = self.ok('--session', 'kit', 'next')
        self.assertIn('NOTE: 1 pullable carry other sessions (retri: 1) or none (0)', out)
        self.assertNotIn('untagged', out)                        # none untagged, no clause


# The owner's Go (Q-1821): a lead may end an `owner` hold on the owner's own act, and nothing else.
LEAD_FORMS = ('todo:T-101 done', 'question:Q-102 answered', 'approval:A-103 decided')
TOP_FORMS = ('when the owner says so', 'todo:T-104 started', 'path:%TEMP%/flag exists',
             'record:Kit:BAR closed')


class LeadUntilOnOwner(unittest.TestCase):
    """policy.lead_until, _until_rows, given_of, read_argv: the three owner-event forms are a
    lead's `block-owner`; every other `--until` on `owner` stays the `unblock-owner` row."""

    setUp = test_policy.CliRole.setUp
    run_tool = test_policy.CliRole.run_tool
    ok = test_policy.CliRole.ok
    refused = test_policy.CliRole.refused
    usage = test_policy.CliRole.usage
    seed = test_policy.CliRole.seed

    def test_the_rows_from_the_text_the_guard_reads(self):
        for form in LEAD_FORMS:
            a = policy.read_argv(test_policy.words('block', 'FOO', '--on', 'owner', '--until', form))
            self.assertEqual(a.given['until'], form)
            self.assertEqual(policy.sort('block', a.given), ['block-owner'], form)
            a = policy.read_argv(test_policy.words('block', 'FOO', '--on', 'owner',
                                                   '--until=' + form))
            self.assertEqual(policy.sort('block', a.given), ['block-owner'], form)
        for form in TOP_FORMS:
            a = policy.read_argv(test_policy.words('block', 'FOO', '--on', 'owner', '--until', form))
            self.assertIn('unblock-owner', policy.sort('block', a.given), form)
        # a value the line does not show is never a lead's
        a = policy.read_argv([('block', True), ('FOO', True), ('--on', True), ('owner', True),
                              ('--until', True), ('$cond', policy.ONE)])
        self.assertIn('unblock-owner', policy.sort('block', a.given))
        self.assertIn('unblock-owner', policy.sort('block', {'on': ['owner'], 'until': True}))
        self.assertEqual(policy.sort('block', {'on': ['BAR'], 'until': 'free text'}), ['block'])

    def test_a_lead_may_set_the_three_forms_and_no_other(self):
        self.seed()
        # the block that adds `owner` may carry the end; then the hold ends on such lines
        self.ok('coordinator', 'block', 'FOO', '--on', 'owner', '--owner-ask', 'which one, Q-101?',
                '--until', LEAD_FORMS[0])
        self.ok('coordinator', 'block', 'FOO', '--on', 'owner', '--owner-ask',
                'which one now, Q-102?', '--until', LEAD_FORMS[1])
        self.ok('coordinator', 'block', 'FOO', '--on', 'owner', '--reason',
                'until A-103 is decided', '--until', LEAD_FORMS[2])
        shown = self.ok(None, 'show', 'FOO')
        for form in LEAD_FORMS:
            self.assertIn('until: owner %s' % form, shown)
        for form in TOP_FORMS:
            out = self.usage('coordinator', 'block', 'FOO', '--on', 'owner', '--reason',
                             'until A-103 is decided', '--until', form)
            self.assertIn('`unblock-owner`', out)
        self.assertEqual(self.ok(None, 'show', 'FOO'), shown)       # nothing written

    def test_the_hint_names_a_command_that_passes(self):
        # the form the usage error names is accepted as given
        self.seed()
        out = self.usage('coordinator', 'block', 'FOO', '--on', 'owner', '--until', 'T-101 done')
        self.assertIn('Instead: block FOO --on owner --until "todo:T-101 done" '
                      '--owner-ask "<ask>"', out)
        self.ok('coordinator', 'block', 'FOO', '--on', 'owner', '--owner-ask', 'which one, Q-101?',
                '--until', 'todo:T-101 done')
        self.assertIn('until: owner todo:T-101 done', self.ok(None, 'show', 'FOO'))

    def test_the_hint_names_the_optional_words_only_when_needed(self):
        self.seed()
        self.ok('coordinator', 'block', 'FOO', '--on', 'owner', '--owner-ask', 'which one, Q-101?',
                '--until', LEAD_FORMS[0])
        # the record holds an owner_ask and is not pulled: neither word is named
        out = self.usage('coordinator', 'block', 'FOO', '--on', 'owner', '--until',
                         'T-822 done').split('example:')[0]     # the tool's own example line follows
        self.assertNotIn('--owner-ask', out)
        self.assertNotIn('--reason', out)
        backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
        backend.publish(smod.Store(backend, rmod.Rules()).load(),
                        priced('FOO', state='pulled', pulled_by='kit/foo', scope='tools/x.py',
                               owner_ask='which one, Q-101?'), 'seed\n')
        out = self.usage('coordinator', 'block', 'FOO', '--on', 'owner', '--until',
                         'T-822 done').split('example:')[0]
        self.assertIn('--until "todo:T-822 done" --reason "<why>"', out)
        self.assertNotIn('--owner-ask', out)

    def test_a_lead_never_ends_a_hold_set_by_hand(self):
        # review finding 1: `owner` held by hand (no `until: owner` line) keeps its own end, as
        # the hub's park leaves it; only the owner schedules it
        self.seed()
        # a hand hold: an older kit's `block --on owner` with no end (no write makes one now)
        backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
        backend.publish(smod.Store(backend, rmod.Rules()).load(),
                        priced('FOO', state='blocked', blocked_on='owner', scope='tools/x.py',
                               owner_ask='which one, Q-101?'), 'seed\n')
        shown = self.ok(None, 'show', 'FOO')
        for form in LEAD_FORMS:
            rc, out = self.run_tool('coordinator', 'block', 'FOO', '--on', 'owner', '--reason',
                                    'until A-103 is decided', '--until', form)
            self.assertEqual(rc, 2, out)
            self.assertIn('held on the owner by hand', out)
            self.assertIn('The owner sets it (the backlog action `unblock-owner`', out)
        # a form that is not a lead's: the plain role refusal, and no hint to a still-refused command
        for text in ('T-822 done', 'when T-101 is done', ''):
            out = self.refused('coordinator', 'block', 'FOO', '--on', 'owner', '--reason',
                               'until A-103 is decided', '--until', text)
            self.assertNotIn('Instead:', out)
        self.assertEqual(self.ok(None, 'show', 'FOO'), shown)       # nothing written
        self.ok(None, 'block', 'FOO', '--on', 'owner', '--reason', 'until A-103 is decided',
                '--until', LEAD_FORMS[2])
        self.assertIn('until: owner %s' % LEAD_FORMS[2], self.ok(None, 'show', 'FOO'))

    def test_the_owner_is_unchanged(self):
        self.seed()
        self.ok(None, 'block', 'FOO', '--on', 'owner', '--owner-ask', 'which one, Q-101?',
                '--until', LEAD_FORMS[0])
        rc, out = self.run_tool(None, 'block', 'FOO', '--on', 'owner', '--reason',
                                'until A-103 is decided', '--until', 'record:Kit:BAR closed')
        self.assertEqual(rc, 2, out)
        self.assertIn('`owner` ends only on an owner event', out)   # USAGE, not the role
        self.assertIn('until: owner todo:T-101 done', self.ok(None, 'show', 'FOO'))


class LeadUntilWithoutTheRoleCheck(StoreCase):
    remote = False

    def test_a_library_caller_follows_the_same_split(self):
        self.seed(rec('FOO'), rec('BAR', state='blocked', blocked_on='owner',
                                  owner_ask='which one, Q-101?'))
        self.verb('block', 'FOO', ['owner'], owner_ask='which one, Q-101?',
                  until='todo:T-101 done')                  # adds `owner`, so it may end it
        self.assertEqual(self.get('FOO').all('until'), ['owner todo:T-101 done'])
        tip = self.remote_tip()
        with self.assertRaises(Refusal) as ctx:
            self.verb('block', 'FOO', ['owner'], until='todo:T-101 started')
        self.assertIn('unblock-owner', str(ctx.exception))
        with self.assertRaises(Refusal) as ctx:             # a hand hold: finding 1
            self.verb('block', 'BAR', ['owner'], until='todo:T-101 done')
        self.assertIn('held on the owner by hand', str(ctx.exception))
        self.assertEqual((self.remote_tip(), self.get('BAR').all('until')), (tip, []))


if __name__ == '__main__':
    unittest.main()
