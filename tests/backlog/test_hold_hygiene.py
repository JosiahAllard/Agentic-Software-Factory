"""Hold hygiene. `check` warns on an `owner` hold that cites nothing (kitlib.backlog.check.
check_hold_citations, never red); `block --on deliberate` needs a reason, any reason
(kitlib.backlog.record.block_citation_error, called by tools/backlog.py); a hold on an item that
closed or retired is the `item: targets` WARN (kitlib.backlog.store_read.dangling_items)."""
import unittest

from kitlib.backlog import check as checkmod
from kitlib.backlog import record as rmod
from kitlib.backlog import store as smod
from kitlib.backlog import store_read

from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.backlog import test_cli
from tests.backlog.helpers import ADD_FLAGS, parse

HELD = dict(state='blocked', blocked_on='owner', owner_ask='which of the two layouts?')
NOTE = 'Blocked on owner (2026-10-10): R-9092: held until the guard rewrite lands'


def snapshot(*recs):
    return store_read.Snapshot(list(recs), None, 'test', rmod.Rules())


def result(snap, name):
    return next(r for r in checkmod.check_store(snap) if r.name == name)


def hold_warnings(*recs):
    return result(snapshot(*recs), checkmod.HOLD_CITATIONS).warnings


class HoldCitations(unittest.TestCase):

    def test_an_uncited_owner_hold_is_one_warning_and_not_red(self):
        res = result(snapshot(parse('FOO', id='FOO', **HELD)), checkmod.HOLD_CITATIONS)
        self.assertEqual(len(res.warnings), 1)
        self.assertIn('`blocked_on: owner` cites no', res.warnings[0].message)
        self.assertIn('so the hold is void', res.warnings[0].message)
        # the form it suggests is one `block --on owner` takes: a hub id, never an R-nnnn alone
        self.assertIn('hub.py questions add --record <REPO>:FOO', res.warnings[0].message)
        self.assertIn('`block FOO --on owner --owner-ask "<Q-nnn: the question>"`',
                      res.warnings[0].message)
        self.assertNotIn('R-nnnn: until', res.warnings[0].message)
        self.assertIsNone(rmod.owner_citation_error('FOO', owner_ask='Q-1027: the question'))
        self.assertIsNotNone(rmod.owner_citation_error('FOO', reason='R-9092: until it lands'))
        self.assertEqual((res.subject, res.findings, res.red), (1, [], False))

    def test_the_block_reason_note_cites_the_hold(self):
        self.assertEqual(hold_warnings(parse('FOO', id='FOO', body=NOTE, **HELD)), [])

    def test_a_question_or_an_item_in_the_note_cites_it(self):
        for cite in ('Q-1027', 'item:EX-OTHER'):
            body = 'Blocked on owner (2026-10-10): waits on %s, until it is answered' % cite
            with self.subTest(cite=cite):
                self.assertEqual(hold_warnings(parse('FOO', id='FOO', body=body, **HELD)), [])

    def test_a_ruling_q_or_t_id_in_the_reason_note_cites_it(self):
        # `block` takes no --ruling: the reason text carries the citation.
        for cite in ('R-9647', 'H-alpha-9647', 'Q-1027', 'T-104'):
            body = ('Blocked on owner (2026-10-10): %s: until no live session uses a '
                    '*-conductor stem' % cite)
            with self.subTest(cite=cite):
                self.assertEqual(hold_warnings(parse('FOO', id='FOO', body=body, **HELD)), [])

    def test_a_q_key_cites_it(self):
        self.assertEqual(hold_warnings(parse('FOO', id='FOO', q='Q-1027', **HELD)), [])

    def test_hold_ruling_resume_and_ref_are_not_citations(self):
        # hold_ruling released a hold and resume unparked one; ref is where the record came from.
        for key, value in (('hold_ruling', 'R-9561'), ('resume', 'R-9561'), ('ref', 'R-9721')):
            with self.subTest(key=key):
                self.assertEqual(len(hold_warnings(parse('FOO', id='FOO', **dict(HELD,
                                                                               **{key: value})))), 1)

    def test_an_id_elsewhere_in_the_body_is_not_a_citation(self):
        body = 'Filed as a follow-up of the round-9 review (R-9721).'
        self.assertEqual(len(hold_warnings(parse('FOO', id='FOO', body=body, **HELD))), 1)

    def test_an_owner_hold_is_cited_by_an_id_in_owner_ask(self):
        cited = parse('FOO', id='FOO', state='blocked', blocked_on='owner',
                      owner_ask='Q-1027: which of the two layouts?')
        bare = parse('BAR', id='BAR', state='blocked', blocked_on='owner',
                     owner_ask='which of the two layouts?')
        warned = hold_warnings(cited, bare)
        self.assertEqual([w.path for w in warned], [bare.path])
        self.assertIn('`blocked_on: owner`', warned[0].message)

    def test_other_blockers_are_not_subjects(self):
        res = result(snapshot(parse('FOO', id='FOO', state='blocked', blocked_on='live-client'),
                              parse('BAZ', id='BAZ', state='blocked', blocked_on='deliberate'),
                              parse('BAR', id='BAR')), checkmod.HOLD_CITATIONS)
        self.assertEqual((res.subject, res.warnings, res.red), (0, [], False))

    def test_only_the_owner_member_of_several_warns(self):
        r = parse('FOO', id='FOO', state='blocked', blocked_on=['owner', 'deliberate'],
                  owner_ask='which of the two layouts?')
        self.assertEqual(len(hold_warnings(r)), 1)

    def test_a_write_is_not_refused_over_a_hold_warning(self):
        # fail_findings is what store.check_change refuses on: warnings stay out of it.
        self.assertEqual(checkmod.fail_findings(snapshot(parse('FOO', id='FOO', **HELD))), [])


class ClosedItemHold(unittest.TestCase):

    def test_a_hold_on_an_item_with_no_record_is_the_item_targets_warning(self):
        # A closed, retired or deleted item has no record (record.py: there is no `closed`).
        snap = snapshot(parse('FOO', id='FOO', state='blocked', blocked_on='item:GONE'),
                        parse('BAR', id='BAR', state='blocked', blocked_on='item:FOO'))
        res = result(snap, rmod.ITEM_TARGETS)
        self.assertEqual([w.path for w in res.warnings], ['backlog/FOO.md'])
        self.assertIn('`item:GONE` names no live record', res.warnings[0].message)
        self.assertFalse(res.red)


class BlockCitationError(unittest.TestCase):

    def test_deliberate_without_a_reason_is_refused_and_any_reason_passes(self):
        for members in (['deliberate'], ['live-client', 'deliberate']):
            with self.subTest(members=members):
                for reason in (None, '  '):
                    err = rmod.block_citation_error(members, reason, 'which?')
                    self.assertIn('`block --on deliberate` needs `--reason', err)
                self.assertIsNone(rmod.block_citation_error(members, 'waiting for the next pass'))

    def test_other_members_are_not_its_subject(self):
        for m in ('owner', 'live-client', 'item:BAR', 'tool:x', 'upstream:y', 'phase:L0'):
            with self.subTest(member=m):
                self.assertIsNone(rmod.block_citation_error([m]))


class BlockCli(unittest.TestCase):
    setUp = test_cli.Cli.setUp
    run_tool = test_cli.Cli.run_tool
    ok = test_cli.Cli.ok

    def test_a_deliberate_block_needs_a_reason_and_no_citation(self):
        self.ok('add', 'FOO', '--summary', 'a thing to hold for now', '--scope', 'a/foo.py',
                *ADD_FLAGS)
        before = self.repo.git('rev-parse', smod.STORE_REF)
        rc, out = self.run_tool('block', 'FOO', '--on', 'deliberate')
        self.assertEqual(rc, 2, out)
        self.assertIn('USAGE: `block --on deliberate` needs `--reason', out)
        self.assertEqual(self.repo.git('rev-parse', smod.STORE_REF), before)
        self.ok('block', 'FOO', '--on', 'deliberate', '--reason',
                'waiting for the next pass over the guard')
        out = self.ok('check')
        self.assertNotIn('WARN', out)


if __name__ == '__main__':
    unittest.main()
