"""Hold hygiene. A hold's citations are the ids its `q`, `owner_ask`, members and `Blocked on`
notes name (kitlib.backlog.record.hold_citations, which the hub's legacy step reads to bind an
older kit's owner hold to its open hub asks); `check` no longer warns on an uncited owner hold:
no write makes a hold with no end now (plan.hold_end_error), which refuses `block --on
deliberate` as a retired member, with a reason or without; a hold on an item that closed or
retired is the `item: targets` WARN (kitlib.backlog.store_read.dangling_items)."""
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


def cited(**kw):
    return rmod.hold_citations(parse('FOO', id='FOO', **kw))


class HoldCitations(unittest.TestCase):

    def test_check_has_no_hold_citation_warning(self):
        self.assertNotIn('hold citations', [r.name for r in checkmod.check_store(
            snapshot(parse('FOO', id='FOO', **HELD)))])
        self.assertEqual(checkmod.fail_findings(snapshot(parse('FOO', id='FOO', **HELD))), [])

    def test_the_block_reason_note_cites_the_hold(self):
        self.assertEqual(cited(body=NOTE, **HELD), ['R-9092'])

    def test_a_ruling_q_t_or_item_in_the_reason_note_cites_it(self):
        # `block` takes no --ruling: the reason text carries the citation.
        for cite in ('R-9647', 'H-alpha-9647', 'Q-1027', 'T-104', 'item:EX-OTHER'):
            body = 'Blocked on owner (2026-10-10): waits on %s, until it is settled' % cite
            with self.subTest(cite=cite):
                self.assertEqual(cited(body=body, **HELD), [cite])

    def test_a_q_key_or_an_owner_ask_cites_it(self):
        self.assertEqual(cited(q='Q-1027', **HELD), ['Q-1027'])
        self.assertEqual(cited(**dict(HELD, owner_ask='Q-1027: which of the two layouts?')),
                         ['Q-1027'])

    def test_hold_ruling_resume_and_ref_are_not_citations(self):
        # hold_ruling released a hold and resume unparked one; ref is where the record came from.
        for key, value in (('hold_ruling', 'R-9561'), ('resume', 'R-9561'), ('ref', 'R-9721')):
            with self.subTest(key=key):
                self.assertEqual(cited(**dict(HELD, **{key: value})), [])

    def test_an_id_elsewhere_in_the_body_is_not_a_citation(self):
        body = 'Filed as a follow-up of the round-9 review (R-9721).'
        self.assertEqual(cited(body=body, **HELD), [])


class ClosedItemHold(unittest.TestCase):

    def test_a_hold_on_an_item_with_no_record_is_the_item_targets_warning(self):
        # A closed, retired or deleted item has no record (record.py: there is no `closed`).
        snap = snapshot(parse('FOO', id='FOO', state='blocked', blocked_on='item:GONE'),
                        parse('BAR', id='BAR', state='blocked', blocked_on='item:FOO'))
        res = result(snap, rmod.ITEM_TARGETS)
        self.assertEqual([w.path for w in res.warnings], ['backlog/FOO.md'])
        self.assertIn('`item:GONE` names no live record', res.warnings[0].message)
        self.assertIn('if it lives in another repo\'s store, hold on `--on condition --until '
                      '"record:<repo>:GONE closed"`', res.warnings[0].message)
        self.assertFalse(res.red)

    def test_a_hold_written_with_another_repo_names_that_repo_and_id(self):
        snap = snapshot(parse('FOO', id='FOO', state='blocked',
                              blocked_on='item:retribution:A-X'))
        res = result(snap, rmod.ITEM_TARGETS)
        self.assertIn('`item:retribution:A-X` names no live record', res.warnings[0].message)
        self.assertIn('hold on `--on condition --until "record:retribution:A-X closed"`',
                      res.warnings[0].message)
        self.assertFalse(res.red)


class BlockCli(unittest.TestCase):
    setUp = test_cli.Cli.setUp
    run_tool = test_cli.Cli.run_tool
    ok = test_cli.Cli.ok

    def test_a_deliberate_block_is_refused_with_a_reason_or_without(self):
        self.ok('add', 'FOO', '--summary', 'a thing to hold for now', '--scope', 'a/foo.py',
                *ADD_FLAGS)
        before = self.repo.git('rev-parse', smod.STORE_REF)
        for reason in ((), ('--reason', 'waiting for the next pass over the guard')):
            with self.subTest(reason=reason):
                rc, out = self.run_tool('block', 'FOO', '--on', 'deliberate', *reason)
                self.assertEqual(rc, 2, out)
                self.assertIn('USAGE: `deliberate` names nothing the kit checks the end of', out)
                self.assertIn('Instead: `block FOO --on item:<ID>`', out)
        self.assertEqual(self.repo.git('rev-parse', smod.STORE_REF), before)


if __name__ == '__main__':
    unittest.main()
